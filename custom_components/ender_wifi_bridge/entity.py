"""Спільне для всіх сутностей."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .coordinator import Bridge


class BridgeEntity(Entity):
    """Сутність, яку оновлює сам принтер."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, bridge: Bridge, key: str) -> None:
        """Key є і частиною unique_id, і ключем перекладу."""
        self.bridge = bridge
        self._attr_translation_key = key
        mac = bridge.entry.unique_id
        self._attr_unique_id = f"{mac}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, mac)},
            connections={(CONNECTION_NETWORK_MAC, mac)},
            name=bridge.entry.title,
            manufacturer="Marlin",
            model="ESP3D",
            configuration_url=f"http://{bridge.client.host}/",
        )

    async def async_added_to_hass(self) -> None:
        """Підписується на оновлення."""
        self.async_on_remove(self.bridge.listen(self.async_write_ha_state))
