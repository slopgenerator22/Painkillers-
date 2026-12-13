"""Установка и удаление службы — те же команды, что в service.bat.

service.bat умеет это только через интерактивное меню (set /p), поэтому
GUI повторяет его команды один в один: разбор general*.bat, подстановки,
`sc create … binPath= …`, запись стратегии в реестр и т.д.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import constants as C
from .batinfo import ServiceBatInfo
from .paths import RepoPaths
from .processes import kill_winws
from .settings_files import (read_game_filter, read_youtube_ws,
                             youtube_ws_substitutions)
from .util import LogFn, null_log
from .winproc import run, service_state

# Подстановки в строках запуска: (шаблон, значение)
_START_RE = re.compile(r'winws2\.exe"', re.I)


def _ireplace(text: str, token: str, value: str) -> str:
    return re.sub(re.escape(token), lambda m: value, text, flags=re.I)


def parse_winws_args(bat_path: Path, paths: RepoPaths, info: ServiceBatInfo) -> str | None:
    """Порт блока «Parsing args» из :service_install. None — команда winws2 не найдена."""
    gf = read_game_filter(paths)
    gfa, gft, gfu = gf.port_values()
    ws_mode = read_youtube_ws(paths, info)
    ws_opts, ws_prof = youtube_ws_substitutions(info, ws_mode)

    subs = [
        ("%BIN%", ".\\"),
        ("%LISTS%", "..\\lists\\"),
        ("%LUA%", "..\\lua\\"),
        ("%GameFilter%", gfa),
        ("%GameFilterTCP%", gft),
        ("%GameFilterUDP%", gfu),
        ("%YoutubeWSOptions%", ws_opts),
        ("%YoutubeWSProfile%", ws_prof),
    ]

    args = "--chdir"
    capture = 0
    text = bat_path.read_text(encoding="utf-8", errors="replace")
    for raw in text.splitlines():
        line = raw.lstrip(" \t")
        if not line or line.startswith(";"):  # for /f пропускает пустые строки и eol=;
            continue
        if capture == 0 and line[:6].lower() == "start ":
            m = _START_RE.search(line)
            if m:
                line = line[m.end():]
                capture = 1
        if capture == 1:
            if line.endswith("^"):
                line = line[:-1]
            else:
                capture = 2
            if line.startswith(" "):
                line = line[1:]
            if line.endswith(" "):
                line = line[:-1]
            for token, value in subs:
                line = _ireplace(line, token, value)
            args = f"{args} {line}"
        if capture == 2:
            break
    if capture != 2:
        return None
    return args


def build_sc_create(paths: RepoPaths, args: str) -> str:
    """Строка `sc create …` в том виде, в каком её собирает service.bat."""
    escaped = args.replace('"', '\\"')
    bin_path = f"{paths.bin}\\"
    return (f'sc create {C.SERVICE_NAME} binPath= "\\"{bin_path}winws2.exe\\" {escaped}" '
            f'DisplayName= "zapret" start= auto')


def install_service(paths: RepoPaths, info: ServiceBatInfo, bat_path: Path,
                    log: LogFn = null_log) -> bool:
    log("info", f"Установка службы: {bat_path.stem}")
    args = parse_winws_args(bat_path, paths, info)
    if args is None:
        log("error", f"Не удалось прочитать команду winws2 из «{bat_path.name}».")
        return False

    # Отдельно запущенная стратегия конфликтует со службой (общий WinDivert).
    kill_winws(log)

    _tcp_enable(log)
    log("info", f"Итоговые аргументы: {args}")

    run(f"net stop {C.SERVICE_NAME}", quiet=True)
    run(f"sc delete {C.SERVICE_NAME}", quiet=True)

    rc, _ = run(build_sc_create(paths, args), log=log)
    if rc != 0:
        log("error", "sc create завершился с ошибкой (нужны права администратора?).")
        return False
    run(f'sc description {C.SERVICE_NAME} "Zapret DPI bypass software"', log=log)
    rc, _ = run(f"sc start {C.SERVICE_NAME}", log=log)
    run(["reg", "add", rf"HKLM\{C.SERVICE_REG_PATH}", "/v", C.SERVICE_REG_VALUE,
         "/t", "REG_SZ", "/d", bat_path.stem, "/f"], log=log)

    state = service_state(C.SERVICE_NAME)
    if rc != 0 or state != "RUNNING":
        log("error", f"Служба создана, но не запущена (состояние: {state}). "
                     "Проверьте антивирус (WinDivert) и службу Base Filtering Engine.")
        return False
    log("ok", f"Служба «{C.SERVICE_NAME}» установлена и запущена со стратегией «{bat_path.stem}».")
    return True


def remove_services(log: LogFn = null_log) -> bool:
    """Порт :service_remove — служба zapret, процессы winws, службы WinDivert."""
    log("info", "Удаление служб…")
    if service_state(C.SERVICE_NAME) is not None:
        run(f"net stop {C.SERVICE_NAME}", log=log)
        run(f"sc delete {C.SERVICE_NAME}", log=log)
    else:
        log("info", f"Служба «{C.SERVICE_NAME}» не установлена.")

    kill_winws(log)

    if service_state("WinDivert") is not None:
        run('net stop "WinDivert"', log=log)
        if service_state("WinDivert") is not None:
            run('sc delete "WinDivert"', log=log)
    run('net stop "WinDivert14"', quiet=True)
    run('sc delete "WinDivert14"', quiet=True)

    left = [n for n in (C.SERVICE_NAME, "WinDivert", "WinDivert14") if service_state(n)]
    if left:
        log("warn", "Остались службы: " + ", ".join(left) +
                    ". Если WinDivert не удаляется, перезагрузите компьютер.")
        return False
    log("ok", "Службы удалены.")
    return True


def _tcp_enable(log: LogFn) -> None:
    rc, out = run(["netsh", "interface", "tcp", "show", "global"], quiet=True)
    ok = any("timestamps" in l.lower() and "enabled" in l.lower() for l in out.splitlines())
    if not ok:
        run(["netsh", "interface", "tcp", "set", "global", "timestamps=enabled"], quiet=True)
