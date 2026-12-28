#!/usr/bin/env python3
"""Applies this printer's tuning on top of a freshly generated Professional Firmware config.
Usage: tune.py <Marlin dir>"""
import re, sys
from pathlib import Path
M = Path(sys.argv[1])

# value None = enable a commented #define, False = disable it, count = expected matches
CFG = [
    # Second port for the ESP32 on the TFT header (USART2)
    ("SERIAL_PORT_2", "2"), ("BAUDRATE_2", "115200"),
    # Input Shaping makes higher acceleration usable; Y carries the heavy 300 mm bed
    ("DEFAULT_MAX_FEEDRATE", "{ 300, 300, 10, 45 }"),
    ("DEFAULT_MAX_ACCELERATION", "{ 2500, 1500, 100, 5000 }"),
    ("DEFAULT_ACCELERATION", "1000"),
    ("DEFAULT_RETRACT_ACCELERATION", "1500"),
    ("DEFAULT_TRAVEL_ACCELERATION", "1500"),
    ("JUNCTION_DEVIATION_MM", "0.04"),
    ("FIL_RUNOUT_ENABLED_DEFAULT", "true"),
    ("LEVELING_BED_TEMP", "60"),
    ("GRID_MAX_POINTS_X", "7", 3),
    ("PREHEAT_1_TEMP_HOTEND", "210"),                                   # PLA, bed stays 60
    ("PREHEAT_3_TEMP_HOTEND", "240"), ("PREHEAT_3_TEMP_BED", "75"),     # PETG
]
ADV = [
    ("SHAPING_MIN_FREQ", "20.0"),       # lets the menu go below 40 Hz, needed for the heavy bed
    ("STEALTHCHOP_XY", False),          # SpreadCycle: more torque and accuracy, a bit louder
    ("STEALTHCHOP_E", False),           # recommended together with Linear Advance
    ("AUTO_REPORT_SD_STATUS", None),    # print progress for the web interface
]

def apply(path, items):
    s = path.read_bytes().decode("utf-8")
    for name, val, *cnt in items:
        want = cnt[0] if cnt else 1
        pat = r"(?m)^([ \t]*)(//[ \t]*)?#define[ \t]+%s\b([ \t]*)(\{[^}\r\n]*\}|[^\s/]+)?" % re.escape(name)
        def sub(m):
            if val is False: return "%s//#define %s%s" % (m[1], name, m[3])
            if val is None:  return "%s#define %s%s" % (m[1], name, m[3])
            return "%s#define %s %s" % (m[1], name, val)
        s, n = re.subn(pat, sub, s)
        if n != want: sys.exit("%s: %s matched %d times, expected %d" % (path.name, name, n, want))
    path.write_bytes(s.encode("utf-8"))

apply(M / "Configuration.h", CFG)
apply(M / "Configuration_adv.h", ADV)

# The Ender-3 V2 screen needs a rewired cable on this board. This printer already has it.
p = M / "Configuration.h"
s = p.read_bytes().decode("utf-8")
s, n = re.subn(r"(?m)^(#define CONFIGURATION_H_VERSION .*)$", r"\1\n#define NO_CONTROLLER_CUSTOM_WIRING_WARNING", s)
if n != 1: sys.exit("CONFIGURATION_H_VERSION matched %d times" % n)
p.write_bytes(s.encode("utf-8"))

# Defined for DWIN screens, used only by multi-serial code, where it does not compile.
p = M / "src/inc/Conditionals-2-LCD.h"
s = p.read_bytes().decode("utf-8")
s, n = re.subn(r"(?m)^[ \t]*#define SERIAL_CATCHALL 0[ \t]*\r?\n", "", s)
if n != 1: sys.exit("SERIAL_CATCHALL matched %d times" % n)
p.write_bytes(s.encode("utf-8"))
