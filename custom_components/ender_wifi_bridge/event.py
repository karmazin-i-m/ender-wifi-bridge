"""Події друку: їх видно в журналі подій, на них зручно вішати автоматизації."""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client import EVENTS
from .coordinator import BridgeConfigEntry
from .entity import BridgeEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: BridgeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Додає сутність подій."""
    async_add_entities([PrintEvent(entry.runtime_data, "print")])


class PrintEvent(BridgeEntity, EventEntity):
    """Остання подія друку."""

    _attr_event_types = EVENTS

    async def async_added_to_hass(self) -> None:
        """Слухає події, а не кожне оновлення температури."""
        self.async_on_remove(self.bridge.listen_events(self._happened))

    @callback
    def _happened(self, kind: str, data: dict[str, Any]) -> None:
        self._trigger_event(kind, data)
        self.async_write_ha_state()
