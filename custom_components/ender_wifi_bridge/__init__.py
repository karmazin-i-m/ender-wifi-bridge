"""Принтер на Marlin за мостом ESP3D."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import Bridge, BridgeConfigEntry, journal_store

PLATFORMS = [Platform.BUTTON, Platform.EVENT, Platform.NUMBER, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: BridgeConfigEntry) -> bool:
    """Запускає з'єднання після того, як сутності готові слухати."""
    bridge = entry.runtime_data = Bridge(hass, entry)
    await bridge.load()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    bridge.start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: BridgeConfigEntry) -> bool:
    """Зупиняє з'єднання: ESP32 приймає лише п'ять одночасно."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.stop()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: BridgeConfigEntry) -> None:
    """Разом з інтеграцією зникає її журнал."""
    await journal_store(hass, entry.entry_id).async_remove()
