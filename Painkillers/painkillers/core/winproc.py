"""Запуск системных команд без окон консоли и разбор их вывода."""
from __future__ import annotations

import ctypes
import re
import subprocess
import sys
from typing import Sequence

from .util import IS_WIN, LogFn, null_log

CREATE_NO_WINDOW = 0x08000000 if IS_WIN else 0


def oem_encoding() -> str:
    if IS_WIN:
        try:
            return f"cp{ctypes.windll.kernel32.GetOEMCP()}"
        except Exception:  # noqa: BLE001
            pass
    return "utf-8"


def decode(data: bytes) -> str:
    if not data:
        return ""
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode(oem_encoding(), errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def run(cmd: str | Sequence[str], *, cwd=None, env=None, timeout: float | None = 120,
        log: LogFn = null_log, quiet: bool = False) -> tuple[int, str]:
    """Выполняет команду, возвращает (код, вывод). Строки вывода уходят в журнал.

    Строка команды (str) передаётся в CreateProcess как есть — это нужно, чтобы
    точно воспроизвести кавычки из service.bat (например, для `sc create`).
    """
    try:
        p = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, ValueError) as e:
        log("error", f"Не удалось запустить команду: {e}")
        return 127, ""
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        out, _ = p.communicate()
        log("error", "Команда не завершилась вовремя и была остановлена.")
        return -1, decode(out)
    text = decode(out)
    if not quiet:
        for line in text.splitlines():
            if line.strip():
                log("cmd", line.rstrip())
    return p.returncode, text


def ps(script: str, *, timeout: float | None = 60, log: LogFn = null_log,
       quiet: bool = True) -> tuple[int, str]:
    return run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
               timeout=timeout, log=log, quiet=quiet)


def is_admin() -> bool:
    if not IS_WIN:
        return True
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def relaunch_as_admin() -> bool:
    """Перезапускает процесс с запросом UAC. True — запрос отправлен, текущий процесс надо закрыть."""
    if not IS_WIN:
        return False
    if getattr(sys, "frozen", False):
        exe, params = sys.executable, " ".join(f'"{a}"' for a in sys.argv[1:])
    else:
        exe = sys.executable
        params = " ".join(f'"{a}"' for a in ["-m", "painkillers", *sys.argv[1:]])
    try:
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
        return rc > 32
    except Exception:  # noqa: BLE001
        return False


# --- службы ----------------------------------------------------------------
_STATE_RE = re.compile(r"STATE\s*:\s*\d+\s+([A-Z_]+)")


def service_state(name: str) -> str | None:
    """RUNNING / STOPPED / STOP_PENDING / … или None, если службы нет (sc query)."""
    rc, out = run(["sc", "query", name], timeout=15, quiet=True)
    if rc != 0:
        return None
    m = _STATE_RE.search(out)
    return m.group(1) if m else "UNKNOWN"


def service_exists(name: str) -> bool:
    return service_state(name) is not None


def sc_query_all() -> str:
    rc, out = run(["sc", "query"], timeout=30, quiet=True)
    return out


def reg_service_strategy() -> str | None:
    """Имя стратегии, с которой установлена служба (get_strategy_name в service.bat)."""
    if not IS_WIN:
        return None
    try:
        import winreg

        from .constants import SERVICE_REG_PATH, SERVICE_REG_VALUE

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, SERVICE_REG_PATH) as k:
            value, _ = winreg.QueryValueEx(k, SERVICE_REG_VALUE)
            return str(value)
    except OSError:
        return None
