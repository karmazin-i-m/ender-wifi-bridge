#!/usr/bin/env bash
# Builds Professional Firmware for the Ender-3 Max Neo with an SKR Mini E3 V3.0. Output: firmware/
set -euo pipefail
FW_TAG=20260106
CFG_REV=96a61d804810a987a081a0435eaa441e97630a9f   # the revision named in the release notes
NAME="Ender-3 Max Neo"
OPTIONS="'Ender3MaxNeo','SKRME3V3','TJC','BLT','UBL','T1','IS','LA','MPC'"
ROOT=$(cd "$(dirname "$0")" && pwd)
B=$ROOT/.build
W=$B/marlin-$FW_TAG
C=$B/cfg-$FW_TAG
OUT=$ROOT/firmware
mkdir -p "$B/dl" "$W" "$C" "$OUT"
[ -x "$B/venv-stm32/bin/pio" ] || { python3 -m venv "$B/venv-stm32"; "$B/venv-stm32/bin/pip" -q install platformio; }

get() { [ -s "$2" ] || { curl -fsSL -o "$2.part" "$1" && mv "$2.part" "$2"; }; }
get "https://codeload.github.com/mriscoc/Ender3V2S1/tar.gz/refs/tags/$FW_TAG" "$B/dl/fw-$FW_TAG.tgz"
get "https://codeload.github.com/mriscoc/Special_Configurations/tar.gz/$CFG_REV" "$B/dl/cfg-$FW_TAG.tgz"
tar xzf "$B/dl/fw-$FW_TAG.tgz" -C "$W" --strip-components=1 --exclude='*/display assets' --exclude='*/screenshots' --exclude='*/gallery'
tar xzf "$B/dl/cfg-$FW_TAG.tgz" -C "$C" --strip-components=1

(cd "$C" && python3 -c "import sys, CreateConfigs as c; sys.exit(bool(c.Generate('$NAME', [$OPTIONS])))" 2>/dev/null)
cp "$C/$NAME/Configuration.h" "$C/$NAME/Configuration_adv.h" "$C/$NAME/Version.h" "$W/Marlin/"
cp "$C/$NAME/platformio.ini" "$W/"
python3 "$ROOT/printer/tune.py" "$W/Marlin"

export PLATFORMIO_CORE_DIR=$B/pio-stm32
cd "$W"
rm -f .pio/build/STM32G0B1RE_btt/firmware-*.bin
"$B/venv-stm32/bin/pio" run -e STM32G0B1RE_btt -j "${JOBS:-4}"
cp .pio/build/STM32G0B1RE_btt/firmware-*.bin "$OUT/printer-$FW_TAG.bin"
ls -l "$OUT"
