"""Пауза, продовження, скасування."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client import Client, Printer
from .const import DOMAIN
from .coordinator import Bridge, BridgeConfigEntry
from .entity import BridgeEntity


@dataclass(frozen=True, kw_only=True)
class BridgeButtonDescription(ButtonEntityDescription):
    """Кнопка: коли доступна й що робить."""

    allowed: Callable[[Printer], bool]
    press: Callable[[Client], Awaitable[None]]


BUTTONS = (
    BridgeButtonDescription(key="pause", allowed=lambda p: p.can_pause, press=lambda c: c.pause()),
    BridgeButtonDescription(key="resume", allowed=lambda p: p.can_resume, press=lambda c: c.resume()),
    BridgeButtonDescription(key="cancel", allowed=lambda p: p.can_cancel, press=lambda c: c.cancel()),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: BridgeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Додає кнопки."""
    async_add_entities(BridgeButton(entry.runtime_data, description) for description in BUTTONS)


class BridgeButton(BridgeEntity, ButtonEntity):
    """Працює лише тоді, коли в цьому є сенс."""

    entity_description: BridgeButtonDescription

    def __init__(self, bridge: Bridge, description: BridgeButtonDescription) -> None:
        """Опис задає поведінку."""
        super().__init__(bridge, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        """Наприклад, «Продовжити» є лише на паузі."""
        return self.entity_description.allowed(self.bridge.printer)

    async def async_press(self) -> None:
        """Перевіряє ще раз: стан міг змінитися між натисканням і виконанням."""
        if not self.available:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_now")
        await self.entity_description.press(self.bridge.client)
