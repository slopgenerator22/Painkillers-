"""Запуск и остановка стратегии (general*.bat → winws2.exe)."""
from __future__ import annotations

import os
import subprocess
import threading
import time
from dataclasses import dataclass, field

import psutil

from . import constants as C
from .paths import RepoPaths
from .strategies import Strategy
from .util import IS_WIN, LogFn, looks_like_error, null_log
from .winproc import CREATE_NO_WINDOW, is_admin, run, service_state


@dataclass
class WinwsProc:
    pid: int
    create_time: float


def list_winws(names=C.WINWS_NAMES) -> list[WinwsProc]:
    found = []
    for p in psutil.process_iter(["pid", "name", "create_time"]):
        try:
            if (p.info["name"] or "").lower() in names:
                found.append(WinwsProc(p.info["pid"], p.info["create_time"] or 0.0))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return found


def kill_winws(log: LogFn = null_log, wait: float = 6.0) -> bool:
    """taskkill /F для winws/winws2 — так же делает service.bat при удалении."""
    if not list_winws():
        return True
    run(["taskkill", "/IM", "winws.exe", "/IM", "winws2.exe", "/F"], quiet=True)
    deadline = time.time() + wait
    while time.time() < deadline:
        if not list_winws():
            return True
        time.sleep(0.2)
    log("error", "winws2.exe не завершился. Закройте его вручную в диспетчере задач.")
    return False


def _console_title(pid: int) -> str | None:
    """Заголовок консольного окна winws2 («zapret: <имя .bat>»), если его удаётся получить."""
    if not IS_WIN:
        return None
    from .winproc import ps

    rc, out = ps(f"(Get-Process -Id {pid} -ErrorAction SilentlyContinue).MainWindowTitle",
                 timeout=10)
    title = out.strip()
    return title or None


def guess_strategy_name(pid: int) -> str | None:
    title = _console_title(pid)
    if title and title.lower().startswith("zapret:"):
        return title.split(":", 1)[1].strip()
    return None


def hide_console_windows(prefix: str = "zapret: ") -> int:
    """Прячет консольные окна «zapret: …» (только классические conhost-окна)."""
    if not IS_WIN:
        return 0
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    hidden = [0]

    def cb(hwnd, _lparam):
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        if cls.value != "ConsoleWindowClass":
            return True
        title = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, title, 512)
        if title.value.lower().startswith(prefix):
            user32.ShowWindow(hwnd, 0)  # SW_HIDE
            hidden[0] += 1
        return True

    try:
        user32.EnumWindows(enum_proc(cb), 0)
    except Exception:  # noqa: BLE001
        pass
    return hidden[0]


@dataclass
class StartResult:
    ok: bool
    message: str = ""
    pid: int | None = None
    create_time: float = 0.0
    script_errors: int = 0
    hint: str = ""
    output: list[str] = field(default_factory=list)


def preflight(paths: RepoPaths) -> str | None:
    """Проверки до запуска. Возвращает человекочитаемую причину отказа или None."""
    if not is_admin():
        return ("Нужны права администратора. Закройте Painkillers и запустите его "
                "«от имени администратора».")
    if not paths.winws2.is_file():
        return ("Не найден bin\\winws2.exe. Скорее всего антивирус удалил или поместил "
                "в карантин файлы запрета. Добавьте папку с запретом в исключения "
                "антивируса и распакуйте архив заново.")
    if not paths.windivert_sys_present():
        return ("В папке bin нет файла WinDivert64.sys — его удалил антивирус "
                "(детект WinDivert / RiskTool). Добавьте папку с запретом в исключения "
                "антивируса или отключите детект PUA, затем распакуйте архив заново.")
    if service_state(C.SERVICE_NAME) == "RUNNING":
        return ("Служба «zapret» уже работает. Запускать стратегию вручную можно только "
                "после её удаления: Сервис → «Удалить службы».")
    return None


def start_strategy(paths: RepoPaths, strategy: Strategy, log: LogFn = null_log) -> StartResult:
    problem = preflight(paths)
    if problem:
        log("error", problem)
        return StartResult(False, problem)

    kill_winws(log)
    log("info", f"Запуск стратегии «{strategy.name}»…")

    env = dict(os.environ)
    # service.bat check_updates при этой переменной ничего не делает —
    # проверку обновлений ведёт сам GUI.
    env["NO_UPDATE_CHECK"] = "1"

    before = {p.pid for p in list_winws()}
    # /s /c ""путь"" — единственный надёжный способ запускать .bat с пробелами и скобками.
    cmdline = f'cmd.exe /d /s /c ""{strategy.file}""'
    try:
        proc = subprocess.Popen(
            cmdline,
            cwd=str(strategy.workdir if strategy.custom else paths.root),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW,
        )
    except OSError as e:
        msg = f"Не удалось запустить {strategy.filename}: {e}"
        log("error", msg)
        return StartResult(False, msg)

    output: list[str] = []
    errors = [0]

    def pump():
        from .winproc import decode

        assert proc.stdout is not None
        for raw in iter(proc.stdout.readline, b""):
            line = decode(raw).strip()
            if not line:
                continue
            output.append(line)
            lvl = "error" if looks_like_error(line) else "cmd"
            if lvl == "error":
                errors[0] += 1
            log(lvl, line)

    t = threading.Thread(target=pump, daemon=True)
    t.start()

    new: WinwsProc | None = None
    deadline = time.time() + 12
    while time.time() < deadline:
        cur = [p for p in list_winws(("winws2.exe",)) if p.pid not in before]
        if cur:
            new = max(cur, key=lambda p: p.create_time)
            break
        if proc.poll() is not None and time.time() > deadline - 9:
            # .bat уже завершился, а winws2 так и не появился
            time.sleep(1.0)
            cur = [p for p in list_winws(("winws2.exe",)) if p.pid not in before]
            if cur:
                new = max(cur, key=lambda p: p.create_time)
            break
        time.sleep(0.25)

    if new is None:
        hint = ("Стратегия не запустилась. Частые причины: антивирус заблокировал WinDivert, "
                "не работает служба Base Filtering Engine, запущен другой обход "
                "(GoodbyeDPI и т.п.) — попробуйте Сервис → «Запустить диагностику».")
        log("error", hint)
        return StartResult(False, hint, script_errors=errors[0], output=output)

    # дать .bat завершиться и спрятать окно winws2
    for _ in range(10):
        if hide_console_windows() or proc.poll() is not None:
            break
        time.sleep(0.2)

    log("ok", f"Стратегия «{strategy.name}» запущена (winws2.exe, PID {new.pid}).")
    return StartResult(True, "ok", new.pid, new.create_time, errors[0], output=output)


def stop_strategy(log: LogFn = null_log) -> bool:
    if not list_winws():
        log("info", "winws2.exe не запущен.")
        return True
    log("info", "Остановка стратегии…")
    ok = kill_winws(log)
    if ok:
        log("ok", "Стратегия остановлена.")
    return ok
