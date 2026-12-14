"""Скачивает Geist Mono (SIL OFL) в assets/fonts. Нужен доступ к raw.githubusercontent.com.

Шрифты уже лежат в assets/fonts; скрипт нужен только чтобы восстановить их, если файлы удалены.
Источник — репозиторий vercel/geist-font (fonts/GeistMono/ttf).
"""
import sys
import urllib.request
from pathlib import Path

BASE = "https://raw.githubusercontent.com/vercel/geist-font/main/"
FILES = {
    "GeistMono-Regular.ttf": "fonts/GeistMono/ttf/GeistMono-Regular.ttf",
    "GeistMono-Medium.ttf": "fonts/GeistMono/ttf/GeistMono-Medium.ttf",
    "OFL.txt": "OFL.txt",
}
OUT = Path(__file__).resolve().parents[1] / "assets" / "fonts"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, path in FILES.items():
        target = OUT / name
        if target.exists() and target.stat().st_size > 0:
            continue
        try:
            with urllib.request.urlopen(BASE + path, timeout=60) as r:
                target.write_bytes(r.read())
        except Exception as e:  # noqa: BLE001
            print(f"Не удалось скачать {name}: {e}")
            return 1
    print("Шрифты на месте:", ", ".join(sorted(p.name for p in OUT.glob("*.ttf"))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
