"""Сталі інтеграції."""

DOMAIN = "ender_wifi_bridge"

CONF_TARGETS = "targets"
CONF_EVENTS = "events"
NOTIFY_EVENTS = ["finished", "runout", "error", "cancelled", "interrupted", "paused", "started"]
NOTIFY_DEFAULT = ["finished", "runout", "error"]

KEEP = 500  # записів у журналі
SHOWN = 20  # записів в атрибуті сенсора

# Тексти сповіщень: переклади інтеграції на них не поширюються
MESSAGES = {
    "uk": {
        "started": "Друк почався",
        "finished": "Друк завершено",
        "cancelled": "Друк скасовано",
        "paused": "Друк на паузі",
        "runout": "Закінчився філамент",
        "error": "Принтер аварійно зупинився",
        "interrupted": "Друк перервався",
    },
    "en": {
        "started": "Print started",
        "finished": "Print finished",
        "cancelled": "Print cancelled",
        "paused": "Print paused",
        "runout": "Out of filament",
        "error": "Printer halted",
        "interrupted": "Print was interrupted",
    },
}
UNITS = {"uk": ("год", "хв"), "en": ("h", "min")}
