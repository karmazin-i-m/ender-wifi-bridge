"""Додавання принтера й налаштування сповіщень."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlowWithReload
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    EntitySelector, EntitySelectorConfig, SelectSelector, SelectSelectorConfig, SelectSelectorMode,
)
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

from .client import CannotConnect, probe
from .const import CONF_EVENTS, CONF_TARGETS, DOMAIN, NOTIFY_DEFAULT, NOTIFY_EVENTS

HOST_SCHEMA = vol.Schema({vol.Required(CONF_HOST): str})
NOTIFY_SCHEMA = vol.Schema({
    vol.Optional(CONF_TARGETS, default=[]): EntitySelector(
        EntitySelectorConfig(domain="notify", multiple=True)
    ),
    vol.Optional(CONF_EVENTS, default=NOTIFY_DEFAULT): SelectSelector(
        SelectSelectorConfig(
            options=NOTIFY_EVENTS, multiple=True, mode=SelectSelectorMode.LIST, translation_key="events"
        )
    ),
})


class BridgeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Знаходить ESP3D за адресою або через DHCP."""

    def __init__(self) -> None:
        """Дані збираються між кроками."""
        self._data: dict[str, Any] = {}

    async def _probe(self, host: str) -> dict[str, Any]:
        info = await probe(async_get_clientsession(self.hass), host)
        self._data = {CONF_HOST: host, CONF_PORT: info["port"]}
        return info

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Адреса вручну."""
        errors = {}
        if user_input:
            try:
                info = await self._probe(user_input[CONF_HOST].strip())
            except CannotConnect:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(format_mac(info["mac"]))
                self._abort_if_unique_id_configured(updates=self._data)
                return await self.async_step_notify()
        return self.async_show_form(
            step_id="user", errors=errors,
            data_schema=self.add_suggested_values_to_schema(HOST_SCHEMA, user_input or {CONF_HOST: "esp3d.local"}),
        )

    async def async_step_dhcp(self, discovery_info: DhcpServiceInfo) -> ConfigFlowResult:
        """ESP32 з'явилася в мережі. Якщо вона вже додана, просто оновлює адресу."""
        await self.async_set_unique_id(format_mac(discovery_info.macaddress))
        self._abort_if_unique_id_configured(updates={CONF_HOST: discovery_info.ip})
        try:
            await self._probe(discovery_info.ip)
        except CannotConnect:
            return self.async_abort(reason="cannot_connect")
        self.context["title_placeholders"] = {"name": discovery_info.ip}
        return await self.async_step_notify()

    async def async_step_notify(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Куди й про що сповіщати."""
        if user_input is None:
            return self.async_show_form(step_id="notify", data_schema=NOTIFY_SCHEMA)
        title = "Принтер" if self.hass.config.language == "uk" else "Printer"
        return self.async_create_entry(title=title, data=self._data, options=user_input)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Нова адреса того самого принтера."""
        errors = {}
        entry = self._get_reconfigure_entry()
        if user_input:
            try:
                info = await self._probe(user_input[CONF_HOST].strip())
            except CannotConnect:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(format_mac(info["mac"]))
                self._abort_if_unique_id_mismatch(reason="another_device")
                return self.async_update_reload_and_abort(entry, data_updates=self._data)
        return self.async_show_form(
            step_id="reconfigure", errors=errors,
            data_schema=self.add_suggested_values_to_schema(HOST_SCHEMA, user_input or dict(entry.data)),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> BridgeOptionsFlow:
        """Налаштування сповіщень."""
        return BridgeOptionsFlow()


class BridgeOptionsFlow(OptionsFlowWithReload):
    """Ті самі поля, що й під час додавання."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Куди й про що сповіщати."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(NOTIFY_SCHEMA, self.config_entry.options),
        )
