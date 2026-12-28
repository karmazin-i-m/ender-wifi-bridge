#!/usr/bin/env bash
# Builds ESP3D + WebUI for the SKR Mini E3 V3.0 TFT header. Output: firmware/
set -euo pipefail
ESP3D_TAG=v3.1.3
WEBUI_TAG=v3.1.0
ROOT=$(cd "$(dirname "$0")" && pwd)
B=$ROOT/.build
SRC=$B/ESP3D
OUT=$ROOT/firmware
mkdir -p "$B" "$OUT"

[ -x "$B/venv/bin/pio" ] || { python3 -m venv "$B/venv"; "$B/venv/bin/pip" -q install platformio esptool; }
[ -d "$SRC/.git" ] || git clone --depth 1 --branch "$ESP3D_TAG" https://github.com/luc-github/ESP3D.git "$SRC"
git -C "$SRC" checkout -q "$ESP3D_TAG" -- esp3d/configuration.h platformio.ini
git -C "$SRC" apply "$ROOT/esp3d/skr-mini-e3.patch"

# WebUI goes into the filesystem image, so nothing has to be uploaded by hand.
mkdir -p "$B/data"
curl -fsSL -o "$B/data/index.html.gz" \
  "https://raw.githubusercontent.com/luc-github/ESP3D-WEBUI/$WEBUI_TAG/dist/Printer3D/Marlin/index.html.gz"
gzip -t "$B/data/index.html.gz"

export PLATFORMIO_CORE_DIR=$B/pio PLATFORMIO_DATA_DIR=$B/data
JOBS=${JOBS:-3}
cd "$SRC"
"$B/venv/bin/pio" run -e esp32dev -j "$JOBS"
"$B/venv/bin/pio" run -e esp32dev -t buildfs
W=$SRC/.pioenvs/esp32dev
cp "$W/firmware.bin" "$OUT/esp3d-app.bin"
cp "$B/data/index.html.gz" "$OUT/index.html.gz"
FS=$W/littlefs.bin
BOOTAPP=$(find "$B/pio/packages" -name boot_app0.bin | head -1)
FS_OFFSET=$("$B/venv/bin/python" - "$W/partitions.bin" <<'PY'
import struct, sys
d = open(sys.argv[1], "rb").read()
for i in range(0, len(d), 32):
    m, t, st, off, size = struct.unpack("<HBBII", d[i:i+12])
    if m == 0x50AA and t == 1 and st in (0x82, 0x83):
        print(hex(off)); break
PY
)
"$B/venv/bin/python" -m esptool --chip esp32 merge-bin -o "$OUT/esp3d-full.bin" \
  --flash-mode dio --flash-size 4MB \
  0x1000 "$W/bootloader.bin" 0x8000 "$W/partitions.bin" 0xe000 "$BOOTAPP" \
  0x10000 "$W/firmware.bin" "$FS_OFFSET" "$FS"
echo "FS offset: $FS_OFFSET"; ls -l "$OUT"
