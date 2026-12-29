"""Стан, прогрес, температури, статистика."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
import time
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass, SensorEntity, SensorEntityDescription, SensorStateClass,
)
from homeassistant.const import (
    EntityCategory, PERCENTAGE, UnitOfLength, UnitOfTemperature, UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .client import STATES, parse_name
from .const import SHOWN
from .coordinator import Bridge, BridgeConfigEntry
from .entity import BridgeEntity

SHIFT = 120  # с: на стільки має зсунутися час завершення, щоб його оновити


@dataclass(frozen=True, kw_only=True)
class BridgeSensorDescription(SensorEntityDescription):
    """Звідки брати значення й чи є воно без зв'язку з принтером."""

    value: Callable[[Bridge], Any]
    offline: bool = False


def _whole(value: float | None) -> int | None:
    return None if value is None else round(value)


def _temperature(key: str) -> BridgeSensorDescription:
    return BridgeSensorDescription(
        key=key,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        value=lambda b: _whole(getattr(b.printer, key)),
    )


def _setting(key: str, digits: int, **more: Any) -> BridgeSensorDescription:
    return BridgeSensorDescription(
        key=key, entity_category=EntityCategory.DIAGNOSTIC, suggested_display_precision=digits,
        value=lambda b: b.printer.settings.get(key), **more,
    )


def _remaining(bridge: Bridge) -> int | None:
    left = bridge.printer.remaining()
    return None if left is None else round(left / 60)


SENSORS = (
    BridgeSensorDescription(
        key="state", device_class=SensorDeviceClass.ENUM, options=STATES, offline=True,
        value=lambda b: b.printer.state(),
    ),
    BridgeSensorDescription(
        key="progress", native_unit_of_measurement=PERCENTAGE,
        value=lambda b: _whole(b.printer.progress and b.printer.progress * 100),
    ),
    BridgeSensorDescription(
        key="remaining", device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES, value=_remaining,
    ),
    BridgeSensorDescription(
        key="file", value=lambda b: (b.printer.job and parse_name(b.printer.job.file)[0]) or None
    ),
    *map(_temperature, ("nozzle", "bed", "nozzle_target", "bed_target")),
    # Власний журнал: точний, але починається з дня встановлення
    BridgeSensorDescription(
        key="finished", state_class=SensorStateClass.TOTAL_INCREASING, offline=True,
        value=lambda b: b.totals["finished"],
    ),
    BridgeSensorDescription(
        key="failed", state_class=SensorStateClass.TOTAL_INCREASING, offline=True,
        value=lambda b: b.totals["failed"],
    ),
    BridgeSensorDescription(
        key="print_time", device_class=SensorDeviceClass.DURATION, offline=True,
        native_unit_of_measurement=UnitOfTime.HOURS, suggested_display_precision=1,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value=lambda b: round(b.totals["seconds"] / 3600, 2),
    ),
    # Лічильники принтера: за весь час, але друком він вважає й звичайний прогрів
    BridgeSensorDescription(
        key="counter_prints", entity_category=EntityCategory.DIAGNOSTIC, value=lambda b: b.printer.prints
    ),
    BridgeSensorDescription(
        key="counter_time", entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.DURATION, native_unit_of_measurement=UnitOfTime.HOURS,
        value=lambda b: _whole(b.printer.print_time and b.printer.print_time / 3600),
    ),
    # Калібрування: лише показуємо, бо міняти його треба біля принтера
    _setting(
        "z_offset", 2, device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.MILLIMETERS,
    ),
    _setting("e_steps", 2, state_class=SensorStateClass.MEASUREMENT),
    _setting("linear_advance", 3, state_class=SensorStateClass.MEASUREMENT),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: BridgeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Додає сенсори."""
    bridge = entry.runtime_data
    async_add_entities([
        *(BridgeSensor(bridge, description) for description in SENSORS),
        FinishSensor(bridge, "finish"),
        LastPrintSensor(bridge, "last_print"),
        FirmwareSensor(bridge, "firmware"),
    ])


class BridgeSensor(BridgeEntity, SensorEntity):
    """Звичайний сенсор."""

    entity_description: BridgeSensorDescription

    def __init__(self, bridge: Bridge, description: BridgeSensorDescription) -> None:
        """Опис задає значення."""
        super().__init__(bridge, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        """Без зв'язку лишаються стан і журнал."""
        return self.entity_description.offline or self.bridge.printer.state() != "offline"

    @property
    def native_value(self) -> Any:
        """Поточне значення."""
        return self.entity_description.value(self.bridge)


class FinishSensor(BridgeEntity, SensorEntity):
    """Коли закінчиться друк. Оцінка тремтить, тож дрібні зсуви пропускаємо."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _shown: float | None = None

    @property
    def available(self) -> bool:
        """Потрібен зв'язок із принтером."""
        return self.bridge.printer.state() != "offline"

    @property
    def native_value(self) -> datetime | None:
        """Час завершення."""
        left = self.bridge.printer.remaining()
        end = None if left is None else time.time() + left
        if end is None or self._shown is None or abs(end - self._shown) > SHIFT:
            self._shown = end
        return None if self._shown is None else dt_util.utc_from_timestamp(self._shown)


class LastPrintSensor(BridgeEntity, SensorEntity):
    """Останній друк, а в атрибутах журнал."""

    _unrecorded_attributes = frozenset({"prints"})

    @property
    def native_value(self) -> str | None:
        """Назва останнього друку."""
        prints = self.bridge.prints
        return (prints[0]["title"] or None) if prints else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Журнал для картки: час уже у форматі, який розуміють шаблони."""
        shown = [
            {
                "title": p["title"], "material": p["material"], "result": p["result"],
                "started": dt_util.as_local(dt_util.utc_from_timestamp(p["started"])).isoformat(),
                "ended": dt_util.as_local(dt_util.utc_from_timestamp(p["ended"])).isoformat(),
                "minutes": round(p["seconds"] / 60),
            }
            for p in self.bridge.prints[:SHOWN]
        ]
        return ({k: v for k, v in shown[0].items() if k != "title"} if shown else {}) | {"prints": shown}


class FirmwareSensor(BridgeEntity, SensorEntity):
    """Версія прошивки, а в атрибуті дата збірки: за нею видно, чи прошивка справді оновилась."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        """Прошивка відома, відколи принтер хоч раз був без діла."""
        return self.bridge.printer.firmware is not None

    @property
    def native_value(self) -> str:
        """Назва й версія."""
        return self.bridge.printer.firmware[0]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Без зайвого: у відповіді M115 є ще й номер плати."""
        firmware = self.bridge.printer.firmware
        return {"built": firmware[1]} if firmware else {}
