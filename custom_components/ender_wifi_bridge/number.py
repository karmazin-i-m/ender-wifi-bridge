"""Температура, швидкість і потік. Змінюються лише під час друку."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.number import (
    NumberDeviceClass, NumberEntity, NumberEntityDescription, NumberMode,
)
from homeassistant.const import PERCENTAGE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client import NOZZLE_MIN, Printer
from .const import DOMAIN
from .coordinator import Bridge, BridgeConfigEntry
from .entity import BridgeEntity


@dataclass(frozen=True, kw_only=True)
class BridgeNumberDescription(NumberEntityDescription):
    """Параметр з client.TUNE і його чинне значення."""

    value: Callable[[Printer], float | None]


def _temperature(key: str, low: int, high: int) -> BridgeNumberDescription:
    return BridgeNumberDescription(
        key=key, device_class=NumberDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        native_min_value=low, native_max_value=high, native_step=5,
        value=lambda p: getattr(p, key),
    )


def _percent(key: str, low: int, high: int, step: int) -> BridgeNumberDescription:
    return BridgeNumberDescription(
        key=key, native_unit_of_measurement=PERCENTAGE,
        native_min_value=low, native_max_value=high, native_step=step,
        value=lambda p: p.settings.get(key),
    )


# Межі ті самі, що й на сторінці принтера
NUMBERS = (
    _temperature("nozzle_target", NOZZLE_MIN, 260),
    _temperature("bed_target", 0, 110),
    _percent("speed", 20, 200, 5),
    _percent("flow", 80, 120, 1),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: BridgeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Додає параметри друку."""
    async_add_entities(BridgeNumber(entry.runtime_data, description) for description in NUMBERS)


class BridgeNumber(BridgeEntity, NumberEntity):
    """Показує лише те, що підтвердив принтер."""

    _attr_mode = NumberMode.BOX
    entity_description: BridgeNumberDescription

    def __init__(self, bridge: Bridge, description: BridgeNumberDescription) -> None:
        """Опис задає межі й звідки брати значення."""
        super().__init__(bridge, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        """Поза друком нагрів дистанційно не вмикається."""
        return self.bridge.printer.can_tune and self.native_value is not None

    @property
    def native_value(self) -> int | None:
        """Чинне значення."""
        value = self.entity_description.value(self.bridge.printer)
        return None if value is None else round(value)

    async def async_set_native_value(self, value: float) -> None:
        """Перевіряє ще раз: друк міг скінчитися, поки сторінка була відкрита."""
        if not self.available:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_now")
        await self.bridge.client.tune(self.entity_description.key, round(value))
