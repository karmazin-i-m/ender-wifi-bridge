# Принтер і його прошивка

Стан на 2026-12-28. Як прошити й відкалібрувати, описано в [головній інструкції](../README.md).

## Принтер

| Вузол | Що стоїть |
|---|---|
| Модель | Creality Ender-3 V2 Max Neo |
| Область друку | 300 × 300 × 320 мм |
| Плата | BIGTREETECH SKR Mini E3 V3.0, STM32G0B1RE |
| Драйвери | TMC2209 на всіх осях; струм X, Y, Z 580 мА, E 700 мА |
| Екран | стоковий TJC, прошивка ProUI, кабель перероблений під SKR |
| Датчик рівня | BLTouch / CR Touch, зсув X −40, Y −12 |
| Датчик філаменту | є, роз'єм E0-STOP, спрацьовує на LOW |
| Сопло | суцільнометалевий хотенд, стоковий термістор (тип 1), до 260 °C |
| Екструдер | стоковий боуден |
| Кулери | `FAN0` обдув моделі, `FAN1` радіатор сопла, `FAN2` плата |
| Wi-Fi | ESP32 з ESP3D на порту TFT |
| Матеріали | PLA, PETG |

## Прошивка

| | |
|---|---|
| Назва | [Professional Firmware](https://github.com/mriscoc/Ender3V2S1) (MRiscoC), реліз **20260106** |
| Основа | Marlin 2.1.4, гілка bugfix-2.1.x |
| Файл | [`firmware/printer-20260106.bin`](../firmware/printer-20260106.bin), 267 748 байтів |
| Зібрано | 2026-12-27 23:55:24, цю дату показує `M115` |
| SHA-256 | `5b49188acfb3db6cdc70bd83670e02413695b7f06fbdb84892c5bf207d78582d` |
| Зайнято | flash 51.8 %, RAM 21.0 % |

Кожна нова збірка скидає налаштування принтера при першому запуску. Повторна прошивка цього самого файлу їх не скидає.

## Як збиралась

Усе робить [`build-printer.sh`](../build-printer.sh):

1. Завантажує вихідний код релізу `20260106`.
2. Завантажує [конфігуратор](https://github.com/mriscoc/Special_Configurations) тієї ревізії, що вказана в описі релізу: `96a61d804810a987a081a0435eaa441e97630a9f`.
3. Генерує чисту конфігурацію. Стара конфігурація принтера не переносилась, за нею лише звірено залізо.
4. Застосовує наші значення з [`tune.py`](tune.py).
5. Збирає середовище `STM32G0B1RE_btt` у PlatformIO 6.2.0, компілятор GCC 12.3.1.

Опції конфігуратора:

| Опція | Що вмикає |
|---|---|
| `Ender3MaxNeo` | розміри, напрямки моторів, кроки |
| `SKRME3V3` | плата SKR Mini E3 V3.0 і TMC2209 |
| `TJC` | екран TJC |
| `BLT` | BLTouch / CR Touch |
| `UBL` | Unified Bed Leveling |
| `T1` | стоковий термістор |
| `IS` | Input Shaping |
| `LA` | Linear Advance |
| `MPC` | керування нагрівом сопла MPC замість PID |

## Що змінено понад конфігуратор

19 параметрів, усі задає `tune.py`. «Типово» означає значення, яке дав конфігуратор.

**Зв'язок з ESP32**

| Параметр | Типово | У нас | Навіщо |
|---|---|---|---|
| `SERIAL_PORT_2` | вимкнено | `2` | порт TFT на платі, USART2 |
| `BAUDRATE_2` | вимкнено | `115200` | швидкість порту TFT |
| `AUTO_REPORT_SD_STATUS` | вимкнено | увімкнено | прогрес друку без постійних запитів |

**Рух**

| Параметр | Типово | У нас | Навіщо |
|---|---|---|---|
| `DEFAULT_MAX_FEEDRATE` | `{ 500, 500, 10, 45 }` | `{ 300, 300, 10, 45 }` | мм/с для X, Y, Z, E |
| `DEFAULT_MAX_ACCELERATION` | `{ 500, 500, 100, 1000 }` | `{ 2500, 1500, 100, 5000 }` | мм/с²; Y менше, бо стіл 300 мм важкий |
| `DEFAULT_ACCELERATION` | `500` | `1000` | прискорення друку |
| `DEFAULT_TRAVEL_ACCELERATION` | `1000` | `1500` | прискорення переміщень |
| `DEFAULT_RETRACT_ACCELERATION` | `800` | `1500` | прискорення відкату |
| `JUNCTION_DEVIATION_MM` | `0.1` | `0.04` | акуратніші кути |
| `SHAPING_MIN_FREQ` | вимкнено | `20.0` | дає налаштувати Input Shaping нижче 40 Гц |
| `STEALTHCHOP_XY` | увімкнено | вимкнено | SpreadCycle: точніше й сильніше, трохи гучніше |
| `STEALTHCHOP_E` | увімкнено | вимкнено | SpreadCycle, рекомендовано разом із Linear Advance |

**Стіл і матеріали**

| Параметр | Типово | У нас | Навіщо |
|---|---|---|---|
| `GRID_MAX_POINTS_X` | `5` | `7` | сітка столу 7×7 |
| `LEVELING_BED_TEMP` | `50` | `60` | температура столу під час вимірювання сітки |
| `PREHEAT_1_TEMP_HOTEND` | `195` | `210` | PLA, стіл 60 °C |
| `PREHEAT_3_TEMP_HOTEND` | `230` | `240` | PETG |
| `PREHEAT_3_TEMP_BED` | `80` | `75` | PETG |
| `FIL_RUNOUT_ENABLED_DEFAULT` | `false` | `true` | датчик філаменту працює одразу |

**Збірка**

| Параметр | Типово | У нас | Навіщо |
|---|---|---|---|
| `NO_CONTROLLER_CUSTOM_WIRING_WARNING` | немає | увімкнено | підтвердження, що кабель екрана вже перероблений під цю плату |

Крім того, з `Conditionals-2-LCD.h` прибрано `SERIAL_CATCHALL`: з двома послідовними портами код із ним не компілюється.

## Що змінив конфігуратор

Порівняно з типовою конфігурацією релізу, яка розрахована на Ender-3 V2 з платою Creality 4.2.2, відрізняється 81 параметр. Головне:

- **увімкнено:** UBL, BLTouch у швидкому режимі, хомінг Z датчиком у центрі столу, Input Shaping X і Y, Linear Advance, MPC, кулер плати;
- **вимкнено:** ручна сітка (Mesh Bed Leveling), PID сопла, S-Curve, Adaptive Step Smoothing.

<details>
<summary>Повний список</summary>

| Параметр | Типово в релізі | Після конфігуратора |
|---|---|---|
| `ADAPTIVE_STEP_SMOOTHING` | увімкнено | вимкнено |
| `ADVANCE_K` | `{ 0.22 } / 0.22` | `{ 0.22 } / 0.0` |
| `AUTO_BED_LEVELING_UBL` | вимкнено | увімкнено |
| `BABYSTEP_ZPROBE_OFFSET` | вимкнено | увімкнено |
| `BAUDRATE` | `250000` | `115200` |
| `BED_TRAMMING_PROBE_TOLERANCE` | `0.1` | `0.05` |
| `BED_TRAMMING_USE_PROBE` | вимкнено | увімкнено |
| `BLTOUCH` | вимкнено | увімкнено |
| `BLTOUCH_HS_EXTRA_CLEARANCE` | `7` | `0` |
| `BLTOUCH_HS_MODE` | вимкнено | `true` |
| `CONTROLLER_FAN_PIN` | вимкнено | `FAN2_PIN` |
| `CUSTOM_MACHINE_NAME` | `"Ender3V2-422-MM"` | `"Ender-3 Max Neo"` |
| `DEFAULT_AXIS_STEPS_PER_UNIT` | `{ 80, 80, 400, 93 }` | `{ 80, 80, 400, 96 }` |
| `DEFAULT_BED_KD` | `624.59` | `1335.09` |
| `DEFAULT_BED_KI` | `85.47` | `76.39` |
| `DEFAULT_BED_KP` | `462.10` | `391.14` |
| `DEFAULT_KD` | `70.18` | `66.64` |
| `DEFAULT_KI` | `1.87` | `2.50` |
| `DEFAULT_KP` | `22.89` | `25.80` |
| `DELAY_BEFORE_PROBING` | вимкнено | `200` |
| `E0_AUTO_FAN_PIN` | `-1` | `PC7` |
| `E0_CURRENT` | `800` | `700` |
| `E0_DRIVER_TYPE` | `TMC2208_STANDALONE` | `TMC2209` |
| `HAS_PLOT` | `1` | вимкнено |
| `HAS_TRAMMING_WIZARD` | вимкнено | `1` |
| `IMPROVE_HOMING_RELIABILITY` | вимкнено | увімкнено |
| `INPUT_SHAPING_X` | вимкнено | увімкнено |
| `INPUT_SHAPING_Y` | вимкнено | увімкнено |
| `INVERT_E0_DIR` | `false` | `true` |
| `INVERT_X_DIR` | `false` | `true` |
| `INVERT_Y_DIR` | `false` | `true` |
| `INVERT_Z_DIR` | `true` | `false` |
| `LEVELING_NOZZLE_TEMP` | `175` | `0` |
| `LIN_ADVANCE` | вимкнено | увімкнено |
| `MESH_BED_LEVELING` | увімкнено | вимкнено |
| `MESH_INSET` | `25` | `40` |
| `MOTHERBOARD` | `BOARD_CREALITY_V4` | `BOARD_BTT_SKR_MINI_E3_V3_0` |
| `MPCTEMP` | вимкнено | увімкнено |
| `MPC_AMBIENT_XFER_COEFF` | `{ 0.068f }` | `{ 0.1257f }` |
| `MPC_AMBIENT_XFER_COEFF_FAN255` | `{ 0.097f }` | `{ 0.1315f }` |
| `MPC_AUTOTUNE_MENU` | вимкнено | увімкнено |
| `MPC_BLOCK_HEAT_CAPACITY` | `{ 16.7f }` | `{ 14.40f }` |
| `MPC_EDIT_MENU` | вимкнено | увімкнено |
| `MPC_SENSOR_RESPONSIVENESS` | `{ 0.22f }` | `{ 0.2187f }` |
| `NEOPIXEL_PIN` | `PA13` | `PA8` |
| `NOZZLE_PARK_POINT` | `{ (X_BED_SIZE + 10), (Y_MAX_POS - 10), 20 }` | `{ -15, (Y_MAX_POS), 20 }` |
| `NOZZLE_TO_PROBE_OFFSET` | `{ 0, 0, 0 }` | `{ -40, -12, -1.80 }` |
| `OPTIMIZED_MESH_STORAGE` | вимкнено | увімкнено |
| `PIDTEMP` | увімкнено | вимкнено |
| `POWER_LOSS_PIN` | вимкнено | `-1` |
| `PROBE_MANUALLY` | увімкнено | вимкнено |
| `PROBING_FANS_OFF` | вимкнено | увімкнено |
| `SERIAL_PORT` | `1` | `-1` |
| `SHAPING_MENU` | вимкнено | увімкнено |
| `S_CURVE_ACCELERATION` | увімкнено | вимкнено |
| `TJC_DISPLAY` | немає | увімкнено |
| `TRAMMING_POINT_XY` | `{ { 29, 29 }, { 199, 29 }, { 199, 199 }, { 29, 199 } }` | `{ { 40, 40 }, { 260, 40 }, { 260, 260 }, { 40, 260 } }` |
| `UBL_SAVE_ACTIVE_ON_M500` | увімкнено | вимкнено |
| `USE_CONTROLLER_FAN` | вимкнено | увімкнено |
| `USE_PROBE_FOR_Z_HOMING` | вимкнено | увімкнено |
| `X_BED_SIZE` | `230` | `300` |
| `X_CURRENT` | `800` | `580` |
| `X_DRIVER_TYPE` | `TMC2208_STANDALONE` | `TMC2209` |
| `X_MAX_POS` | `248` | `305` |
| `X_MIN_POS` | `0` | `-24` |
| `X_STALL_SENSITIVITY` | `8` | `72` |
| `Y_BED_SIZE` | `230` | `300` |
| `Y_CURRENT` | `800` | `580` |
| `Y_DRIVER_TYPE` | `TMC2208_STANDALONE` | `TMC2209` |
| `Y_MAX_POS` | `231` | `300` |
| `Y_MIN_POS` | `0` | `-4` |
| `Y_STALL_SENSITIVITY` | `8` | `70` |
| `Z_AFTER_HOMING` | `5` | вимкнено |
| `Z_CLEARANCE_DEPLOY_PROBE` | `10` | `5` |
| `Z_CURRENT` | `800` | `580` |
| `Z_DRIVER_TYPE` | `TMC2208_STANDALONE` | `TMC2209` |
| `Z_MAX_POS` | `250` | `320` |
| `Z_MIN_PROBE_REPEATABILITY_TEST` | вимкнено | увімкнено |
| `Z_PROBE_LOW_POINT` | `-2` | `-3` |
| `Z_SAFE_HOMING` | вимкнено | увімкнено |
| `Z_STALL_SENSITIVITY` | вимкнено | `10` |

</details>

## Після калібрування

Ці значення збережені в пам'яті принтера, а не в прошивці: Z-offset, E-steps, MPC і сітка столу. Числа й команди є в [головній інструкції](../README.md#відкалібровані-значення).

Ще не відкалібровані й працюють із типовими значеннями: Input Shaping (40 Гц для X і Y) та Linear Advance (K = 0, тобто вимкнено).
