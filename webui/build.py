#!/usr/bin/env python3
"""Збирає веб-сторінку для ESP32 з webui/index.html.

  python3 webui/build.py            -> firmware/ui.html.gz    (для ESP32, без симулятора)
  python3 webui/build.py demo FILE  -> FILE                   (демо з симулятором принтера)
"""
import gzip
import pathlib
import re
import sys

root = pathlib.Path(__file__).resolve().parent
page = (root / "index.html").read_text(encoding="utf-8")

if sys.argv[1:2] == ["demo"]:
    out = pathlib.Path(sys.argv[2])
    out.write_text(page.replace("<script>\n{", "<script>window.DEMO=1</script>\n<script>\n{", 1), encoding="utf-8")
    print(out)
else:
    page, cut = re.subn(r"/\*DEMO\*/.*?/\*END\*/\n", "", page, flags=re.S)
    page, tag = re.subn(r'<meta name="claude:search".*?>\n', "", page)
    if (cut, tag) != (1, 1):
        sys.exit("Не знайшов демо-блок або службовий тег, збірку зупинено")
    data = gzip.compress(page.encode(), 9, mtime=0)
    out = root.parent / "firmware" / "ui.html.gz"
    out.write_bytes(data)
    print(f"{out}: {len(data)} байтів")
