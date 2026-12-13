"""Диагностика и очистка кэша Discord — порт :service_diagnostics и :clear_discord_cache."""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import psutil

from . import constants as C
from .paths import RepoPaths
from .util import IS_WIN, LogFn, null_log
from .winproc import run, sc_query_all, service_state

CONFLICTING_BYPASS = ("GoodbyeDPI", "discordfix_zapret", "winws1", "winws2")


@dataclass
class DiagResult:
    problems: int = 0
    warnings: int = 0
    conflicts: list[str] = field(default_factory=list)  # найденные службы-конфликты


def _process_running(name: str) -> bool:
    for p in psutil.process_iter(["name"]):
        try:
            if (p.info["name"] or "").lower() == name.lower():
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


def _reg_value(hive, path: str, name: str):
    if not IS_WIN:
        return None
    import winreg

    try:
        with winreg.OpenKey(hive, path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def _doh_configured() -> bool:
    if not IS_WIN:
        return False
    import winreg

    base = r"System\CurrentControlSet\Services\Dnscache\InterfaceSpecificParameters"

    def walk(path: str) -> bool:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as k:
                try:
                    flags, _ = winreg.QueryValueEx(k, "DohFlags")
                    if isinstance(flags, int) and flags > 0:
                        return True
                except OSError:
                    pass
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(k, i)
                    except OSError:
                        break
                    i += 1
                    if walk(path + "\\" + sub):
                        return True
        except OSError:
            pass
        return False

    return walk(base)


def run_diagnostics(paths: RepoPaths, log: LogFn = null_log) -> DiagResult:
    res = DiagResult()

    def good(t: str) -> None:
        log("ok", t)

    def warn(t: str) -> None:
        res.warnings += 1
        log("warn", t)

    def bad(t: str) -> None:
        res.problems += 1
        log("error", t)

    log("info", "Диагностика…")
    good(f"Zapret установлен в: '{paths.root}'")

    # Base Filtering Engine
    if service_state("BFE") == "RUNNING":
        good("Base Filtering Engine: проверка пройдена")
    else:
        bad("[X] Служба Base Filtering Engine не запущена — она нужна для работы zapret")

    # Системный прокси
    proxy_on = False
    if IS_WIN:
        import winreg

        ie = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
        proxy_on = _reg_value(winreg.HKEY_CURRENT_USER, ie, "ProxyEnable") == 1
        if proxy_on:
            server = _reg_value(winreg.HKEY_CURRENT_USER, ie, "ProxyServer")
            warn(f"[?] Включён системный прокси: {server}. Убедитесь, что он корректен, "
                 "или отключите, если не используете")
    if not proxy_on:
        good("Прокси: проверка пройдена")

    # TCP timestamps
    rc, out = run(["netsh", "interface", "tcp", "show", "global"], quiet=True)
    if any("timestamps" in l.lower() and "enabled" in l.lower() for l in out.splitlines()):
        good("TCP timestamps: проверка пройдена")
    else:
        warn("[?] TCP timestamps выключены. Включаю…")
        rc, _ = run(["netsh", "interface", "tcp", "set", "global", "timestamps=enabled"],
                    quiet=True)
        if rc == 0:
            good("TCP timestamps успешно включены")
        else:
            bad("[X] Не удалось включить TCP timestamps")

    # Adguard
    if _process_running("AdguardSvc.exe"):
        bad("[X] Найден процесс Adguard — он может мешать Discord "
            "(https://github.com/Flowseal/zapret-discord-youtube/issues/417)")
    else:
        good("Adguard: проверка пройдена")

    services_text = sc_query_all()
    svc_lines = services_text.splitlines()

    def any_line(*terms: str) -> bool:
        return any(all(t.lower() in l.lower() for t in terms) for l in svc_lines)

    if any_line("Killer"):
        bad("[X] Найдены службы Killer — они конфликтуют с zapret "
            "(https://github.com/Flowseal/zapret-discord-youtube/issues/2512)")
    else:
        good("Killer: проверка пройдена")

    if any_line("Intel", "Connectivity", "Network"):
        bad("[X] Найдена служба Intel Connectivity Network Service — она конфликтует с zapret "
            "(https://github.com/ValdikSS/GoodbyeDPI/issues/541#issuecomment-2661670982)")
    else:
        good("Intel Connectivity: проверка пройдена")

    if any_line("TracSrvWrapper") or any_line("EPWD"):
        bad("[X] Найдены службы Check Point — они конфликтуют с zapret. "
            "Попробуйте удалить Check Point")
    else:
        good("Check Point: проверка пройдена")

    if any_line("SmartByte"):
        bad("[X] Найдены службы SmartByte — они конфликтуют с zapret. "
            "Удалите или отключите SmartByte в services.msc")
    else:
        good("SmartByte: проверка пройдена")

    # Путь с кириллицей / OneDrive
    root_s = str(paths.root) + "\\"
    if re.search("[\u0430-\u044f\u0410-\u042f\u0451\u0401]", root_s):
        warn("[?] Путь к zapret содержит кириллицу. Если обход не работает, перенесите "
             "папку, например, в C:\\zapret")
    else:
        good("Путь без кириллицы: проверка пройдена")

    onedrive = os.environ.get("OneDrive")
    if onedrive and root_s.lower().startswith(onedrive.lower().rstrip("\\") + "\\"):
        bad("[X] Zapret находится в папке OneDrive. Если обход не работает, перенесите "
            "папку, например, в C:\\zapret")
    else:
        good("OneDrive: проверка пройдена")

    # WinDivert64.sys
    if not paths.windivert_sys_present():
        bad("WinDivert64.sys НЕ найден в папке bin — вероятно, его удалил антивирус. "
            "Добавьте папку запрета в исключения антивируса (или отключите детект PUA) "
            "и распакуйте архив заново.")

    # VPN
    vpn = [l.split(":", 1)[1].strip() for l in svc_lines
           if ":" in l and re.search(r"VPN|HappService", l, re.I)]
    if vpn:
        warn(f"[?] Найдены службы VPN: {', '.join(vpn)}. Некоторые VPN конфликтуют с zapret — "
             "убедитесь, что все VPN отключены")
    else:
        good("VPN: проверка пройдена")

    # Secure DNS
    if _doh_configured():
        good("Безопасный DNS: проверка пройдена")
    else:
        warn("[?] Настройте безопасный DNS (DoH) в браузере у стороннего провайдера. "
             "В Windows 11 шифрованный DNS можно включить в настройках ОС")

    # hosts
    hosts = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/drivers/etc/hosts"
    try:
        htext = hosts.read_text(encoding="utf-8", errors="replace").lower()
        if "youtube.com" in htext or "youtu.be" in htext:
            warn("[?] В hosts есть записи youtube.com / youtu.be — это может мешать доступу к YouTube")
    except OSError:
        pass

    # Остаточный WinDivert при неработающем winws2
    winws_running = _process_running("winws2.exe")
    wd = service_state("WinDivert")
    if not winws_running and wd in ("RUNNING", "STOP_PENDING"):
        warn("[?] winws2.exe не запущен, но служба WinDivert активна. Пытаюсь удалить WinDivert…")
        run('net stop "WinDivert"', quiet=True)
        run('sc delete "WinDivert"', quiet=True)
        if service_state("WinDivert") is not None:
            bad("[X] Не удалось удалить WinDivert. Проверяю конфликтующие службы…")
            if service_state("GoodbyeDPI") is not None:
                warn("[?] Найдена конфликтующая служба GoodbyeDPI. Останавливаю и удаляю…")
                run('net stop "GoodbyeDPI"', quiet=True)
                run('sc delete "GoodbyeDPI"', quiet=True)
                run('net stop "WinDivert"', quiet=True)
                run('sc delete "WinDivert"', quiet=True)
                if service_state("WinDivert") is None:
                    good("WinDivert удалён после удаления конфликтующих служб")
                else:
                    bad("[X] WinDivert всё ещё не удаляется. Проверьте вручную, "
                        "не использует ли его другой обход.")
            else:
                bad("[X] Конфликтующих служб не найдено. Проверьте вручную, "
                    "не использует ли WinDivert другой обход.")
        else:
            good("WinDivert успешно удалён")

    # Конфликтующие обходы — удаление только после подтверждения в GUI
    res.conflicts = [n for n in CONFLICTING_BYPASS if service_state(n) is not None]
    if res.conflicts:
        bad("[X] Найдены конфликтующие службы обхода: " + ", ".join(res.conflicts))

    if res.problems == 0 and res.warnings == 0:
        log("ok", "Диагностика завершена: проблем не найдено.")
    else:
        log("info", f"Диагностика завершена: проблем — {res.problems}, предупреждений — "
                    f"{res.warnings}.")
    return res


def remove_conflicts(names: list[str], log: LogFn = null_log) -> None:
    for n in names:
        log("warn", f"Остановка и удаление службы: {n}")
        run(f'net stop "{n}"', quiet=True)
        rc, _ = run(f'sc delete "{n}"', quiet=True)
        if service_state(n) is None:
            log("ok", f"Служба удалена: {n}")
        else:
            log("error", f"[X] Не удалось удалить службу: {n}")
    for n in C.WINDIVERT_SERVICES:
        run(f'net stop "{n}"', quiet=True)
        run(f'sc delete "{n}"', quiet=True)


# --------------------------------------------------------------------------
# Кэш Discord
# --------------------------------------------------------------------------
_DISCORD_VARIANTS = [
    ("Discord.exe", "Discord", "discord"),
    ("DiscordPTB.exe", "Discord PTB", "discordptb"),
    ("DiscordCanary.exe", "Discord Canary", "discordcanary"),
    ("DiscordDevelopment.exe", "Discord Development", "discorddevelopment"),
]
_CACHE_DIRS = ("Cache", "Code Cache", "GPUCache")


def clear_discord_cache(log: LogFn = null_log) -> bool:
    appdata = os.environ.get("APPDATA")
    found = False
    ok_all = True
    log("info", "Очистка кэша Discord…")
    for proc_name, title, folder in _DISCORD_VARIANTS:
        base = Path(appdata) / folder if appdata else None
        if not base or not base.is_dir():
            continue
        found = True
        if _process_running(proc_name):
            log("info", f"{title} запущен, закрываю…")
            rc, _ = run(["taskkill", "/IM", proc_name, "/F"], quiet=True)
            if rc == 0:
                log("ok", f"{title} закрыт")
            else:
                log("error", f"Не удалось закрыть {title}")
        for d in _CACHE_DIRS:
            p = base / d
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
                if p.exists():
                    ok_all = False
                    log("error", f"Не удалось удалить {p}")
                else:
                    log("ok", f"Удалено: {p}")
            else:
                log("warn", f"{p} не существует")
    if not found:
        log("error", "Установки Discord не найдены")
        return False
    return ok_all
