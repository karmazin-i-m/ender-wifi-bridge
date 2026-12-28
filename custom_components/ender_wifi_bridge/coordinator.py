"""З'єднує принтер із Home Assistant: оновлення, журнал друків, сповіщення."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store

from .client import Client, Job, Printer, job_to_dict
from .const import (
    CONF_EVENTS, CONF_TARGETS, DOMAIN, KEEP, MESSAGES, NOTIFY_DEFAULT, UNITS,
)

_LOGGER = logging.getLogger(__name__)

EVERY = 10  # с між звичайними оновленнями: температура йде щодві секунди, базі стільки не треба
SAVE_EVERY = 300  # с між збереженнями поточного друку

type BridgeConfigEntry = ConfigEntry[Bridge]


def journal_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """Файл журналу одного принтера."""
    return Store(hass, 1, f"{DOMAIN}.{entry_id}")


class Bridge:
    """Один принтер у Home Assistant."""

    def __init__(self, hass: HomeAssistant, entry: BridgeConfigEntry) -> None:
        """З'єднання відкриє start()."""
        self.hass, self.entry = hass, entry
        self.printer = Printer(self._event)
        self.client = Client(
            async_get_clientsession(hass), entry.data[CONF_HOST], entry.data[CONF_PORT],
            self.printer, self._update,
        )
        self.store = journal_store(hass, entry.entry_id)
        self.prints: list[dict[str, Any]] = []  # найновіший перший
        self.totals = {"finished": 0, "failed": 0, "seconds": 0}
        self._listeners: list[CALLBACK_TYPE] = []
        self._event_listeners: list[Callable[[str, dict[str, Any]], None]] = []
        self._later: CALLBACK_TYPE | None = None
        self._task: asyncio.Task[None] | None = None
        self._told = self._saved = 0.0

    async def load(self) -> None:
        """Читає журнал і друк, який тривав до перезапуску."""
        if data := await self.store.async_load():
            self.prints, self.totals = data["prints"], data["totals"]
            self.printer.job = Job(**data["job"]) if data["job"] else None

    @callback
    def start(self) -> None:
        """Тримає з'єднання у фоні: вимкнений принтер запуску Home Assistant не заважає."""
        self._task = self.entry.async_create_background_task(
            self.hass, self.client.run(), f"{DOMAIN} {self.entry.title}"
        )

    async def stop(self) -> None:
        """Закриває сокет і зберігає журнал."""
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        if self._later:
            self._later()
            self._later = None
        await self.store.async_save(self._data())

    def _data(self) -> dict[str, Any]:
        return {"prints": self.prints, "totals": self.totals, "job": job_to_dict(self.printer.job)}

    @callback
    def listen(self, update: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Підписка на оновлення стану."""
        self._listeners.append(update)
        return lambda: self._listeners.remove(update)

    @callback
    def listen_events(self, update: Callable[[str, dict[str, Any]], None]) -> CALLBACK_TYPE:
        """Підписка на події друку."""
        self._event_listeners.append(update)
        return lambda: self._event_listeners.remove(update)

    @callback
    def _update(self, important: bool) -> None:
        wait = self._told + EVERY - time.time()
        if important or wait <= 0:
            self._tell()
        elif not self._later:
            self._later = async_call_later(self.hass, wait, self._tell)

    @callback
    def _tell(self, _now: Any = None) -> None:
        if self._later:
            self._later()
            self._later = None
        self._told = time.time()
        for update in list(self._listeners):
            update()
        if self.printer.job and self._told - self._saved > SAVE_EVERY:
            self._save()

    @callback
    def _save(self) -> None:
        self._saved = time.time()
        self.store.async_delay_save(self._data, 1)

    @callback
    def _event(self, kind: str, data: dict[str, Any]) -> None:
        if "result" in data:
            self.prints = [data, *self.prints][:KEEP]
            self.totals = {
                "finished": self.totals["finished"] + (kind == "finished"),
                "failed": self.totals["failed"] + (kind != "finished"),
                "seconds": self.totals["seconds"] + data["seconds"],
            }
        self._save()
        for update in list(self._event_listeners):
            update(kind, data)
        if kind in self.entry.options.get(CONF_EVENTS, NOTIFY_DEFAULT):
            for target in self.entry.options.get(CONF_TARGETS, []):
                self.entry.async_create_background_task(
                    self.hass, self._notify(target, kind, data), f"{DOMAIN} notify"
                )

    async def _notify(self, target: str, kind: str, data: dict[str, Any]) -> None:
        language = "uk" if self.hass.config.language == "uk" else "en"
        parts = [data.get("title") or self.entry.title]
        if minutes := round(data.get("seconds", 0) / 60):
            hour, minute = UNITS[language]
            parts.append(" ".join(
                f"{n} {unit}" for n, unit in ((minutes // 60, hour), (minutes % 60, minute)) if n
            ))
        if reason := data.get("reason"):
            parts.append(reason)
        try:
            await self.hass.services.async_call(
                "notify", "send_message",
                {"entity_id": target, "title": MESSAGES[language][kind], "message": ", ".join(parts)},
                blocking=True,
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Не вдалося надіслати сповіщення на %s: %s", target, err)
