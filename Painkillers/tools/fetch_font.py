"""Скачивает Geist Mono (SIL OFL) в assets/fonts. Нужен доступ к github.com.

Источник — релиз vercel/geist-font. Берём статические TTF Regular/Medium.
"""
import io
import sys
import urllib.request
import zipfile
from pathlib import Path

URL = "https://github.com/vercel/geist-font/releases/download/1.4.01/Geist-1.4.01.zip"
WANT = {"GeistMono-Regular.ttf", "GeistMono-Medium.ttf"}
OUT = Path(__file__).resolve().parents[1] / "assets" / "fonts"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(URL, timeout=60) as r:
        data = r.read()
    found = set()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name in z.namelist():
            base = name.rsplit("/", 1)[-1]
            if base in WANT and "/ttf/" in name.lower() or base in WANT and name.lower().endswith(".ttf"):
                (OUT / base).write_bytes(z.read(name))
                found.add(base)
            if base.upper().startswith("OFL"):
                (OUT / "OFL.txt").write_bytes(z.read(name))
    if not found:
        print("В архиве не нашлись файлы GeistMono-*.ttf — положите шрифт в assets/fonts вручную.")
        return 1
    print("Шрифты сохранены:", ", ".join(sorted(found)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
