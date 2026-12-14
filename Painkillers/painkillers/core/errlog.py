"""Запись необработанных ошибок в errors.log (в оконной сборке stderr недоступен).

Исключения в Qt-обработчиках (например, paintEvent) иначе исчезают бесследно: окно просто
рисуется неправильно. Теперь traceback попадает в %LOCALAPPDATA%\\Painkillers\\errors.log.
"""
from __future__ import annotations

import sys
import threading
import time
import traceback
from pathlib import Path

_path: Path | None = None
_seen: set[str] = set()
_lock = threading.Lock()


def _write(text: str) -> None:
    if _path is None:
        return
    try:
        with _lock, open(_path, "a", encoding="utf-8") as f:
            f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n{text}\n")
    except OSError:
        pass


def install(path: Path) -> None:
    """Подключает запись ошибок в файл; безопасно вызывать один раз при старте."""
    global _path
    _path = path
    try:
        if path.exists() and path.stat().st_size > 500_000:
            path.replace(path.with_suffix(".old"))
    except OSError:
        pass
    if sys.stderr is None:  # PyInstaller без консоли
        sys.stderr = open(path.with_suffix(".stderr"), "a", encoding="utf-8")  # noqa: SIM115
    if sys.stdout is None:
        sys.stdout = sys.stderr

    def hook(etype, value, tb) -> None:
        _write("".join(traceback.format_exception(etype, value, tb)))
        try:
            sys.__excepthook__(etype, value, tb)
        except Exception:  # noqa: BLE001
            pass

    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)


def report(exc: BaseException, where: str = "") -> None:
    """Записывает пойманное исключение (каждое место — один раз, чтобы не раздувать файл)."""
    key = f"{where}:{type(exc).__name__}:{exc}"
    if key in _seen:
        return
    _seen.add(key)
    _write(f"[{where}]\n" + "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
