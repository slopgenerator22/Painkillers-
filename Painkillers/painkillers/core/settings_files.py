"""Флаги и списки запрета — те же файлы и форматы, что использует service.bat.

Game Filter       utils/game_filter.enabled   (mode=…, tcp=…, udp=…)
YouTube WS        utils/youtube_ws.enabled    (mode=…)
Автопроверка      utils/check_updates.enabled (наличие файла)
IPSet Filter      lists/ipset-all.txt (+ .backup) — none / loaded / any
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

from . import constants as C
from .batinfo import ServiceBatInfo
from .paths import RepoPaths

CRLF = "\r\n"


# --------------------------------------------------------------------------
# Game Filter
# --------------------------------------------------------------------------
GAME_MODES = ("disabled", "all", "tcp", "udp")
GAME_MODE_TITLES = {
    "disabled": "выключен",
    "all": "TCP и UDP",
    "tcp": "только TCP",
    "udp": "только UDP",
}

_RANGE_ITEM_RE = re.compile(r"^[1-9][0-9]*(-[1-9][0-9]*)?$")


def validate_port_ranges(text: str | None) -> str | None:
    """Порт service.bat :validate_game_filter_range. None — значение некорректно."""
    if text is None:
        return None
    s = text.replace(" ", "")
    if not s:
        return None
    for item in s.split(","):
        if not _RANGE_ITEM_RE.match(item):
            return None
        a, _, b = item.partition("-")
        b = b or a
        if len(a) > 5 or len(b) > 5:
            return None
        if int(a) > 65535 or int(b) > 65535 or int(a) > int(b):
            return None
    return s


@dataclass
class GameFilter:
    mode: str = "disabled"
    tcp: str = C.GAME_FILTER_DEFAULT_RANGE
    udp: str = C.GAME_FILTER_DEFAULT_RANGE

    @property
    def enabled(self) -> bool:
        return self.mode != "disabled"

    def port_values(self) -> tuple[str, str, str]:
        """(%GameFilter%, %GameFilterTCP%, %GameFilterUDP%) как в game_switch_status."""
        off = C.GAME_FILTER_OFF_PORT
        if self.mode == "all":
            return self.tcp, self.tcp, self.udp
        if self.mode == "tcp":
            return self.tcp, self.tcp, off
        if self.mode == "udp":
            return self.udp, off, self.udp
        return off, off, off


def read_game_filter(paths: RepoPaths) -> GameFilter:
    gf = GameFilter()
    try:
        text = paths.game_flag.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return gf
    mode = "disabled"
    tcp_c = udp_c = None
    for raw in text.splitlines():
        if not raw.strip():
            continue
        key, _, val = raw.partition("=")
        k = key.lower()
        if k == "mode":
            mode = val.strip()
        elif k == "all":
            mode = "all"
        elif k == "udp":
            if val == "":
                mode = "udp"
            else:
                udp_c = val
        elif k == "tcp":
            if val == "":
                mode = "tcp"
            else:
                tcp_c = val
    t = validate_port_ranges(tcp_c)
    u = validate_port_ranges(udp_c)
    if t:
        gf.tcp = t
    if u:
        gf.udp = u
    gf.mode = mode.lower() if mode.lower() in GAME_MODES else "disabled"
    return gf


def write_game_filter(paths: RepoPaths, gf: GameFilter) -> None:
    body = f"mode={gf.mode}{CRLF}tcp={gf.tcp}{CRLF}udp={gf.udp}{CRLF}"
    paths.game_flag.write_bytes(body.encode("utf-8"))


def set_game_mode(paths: RepoPaths, mode: str) -> GameFilter:
    if mode not in GAME_MODES:
        raise ValueError(mode)
    gf = read_game_filter(paths)
    gf.mode = mode
    write_game_filter(paths, gf)
    return gf


# --------------------------------------------------------------------------
# YouTube WS
# --------------------------------------------------------------------------
DEFAULT_YT_MODE = "ws-disorder"  # режим, когда файла флага ещё нет
_YT_LINE_RE = re.compile(r"^mode=([a-z][a-z0-9-]*)$", re.I)


def read_youtube_ws(paths: RepoPaths, info: ServiceBatInfo) -> str:
    requested = None
    if not paths.ytws_flag.exists():
        requested = DEFAULT_YT_MODE
    else:
        try:
            text = paths.ytws_flag.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        for line in text.splitlines():
            m = _YT_LINE_RE.match(line.strip("\r\n"))
            if m:
                requested = m.group(1)
    if requested:
        mode = info.ws_mode(requested)
        if mode:
            return mode.name
    return "disabled"  # неизвестное значение трактуется как «выключен»


def write_youtube_ws(paths: RepoPaths, mode: str) -> None:
    paths.ytws_flag.write_bytes(f"mode={mode}{CRLF}".encode("utf-8"))


def youtube_ws_substitutions(info: ServiceBatInfo, mode_name: str) -> tuple[str, str]:
    """(%YoutubeWSOptions%, %YoutubeWSProfile%) для выбранного режима."""
    mode = info.ws_mode(mode_name)
    if mode is None or mode.name.lower() == "disabled":
        return "", ""
    options = info.ws_options
    if mode.extra:
        options = f"{options} {mode.extra}"
    profile = re.sub(r"%YoutubeWSActions%", lambda m: mode.actions, info.ws_profile, flags=re.I)
    return options, profile


# --------------------------------------------------------------------------
# Автопроверка обновлений
# --------------------------------------------------------------------------
def auto_update_enabled(paths: RepoPaths) -> bool:
    return paths.check_updates_flag.exists()


def set_auto_update(paths: RepoPaths, enabled: bool) -> None:
    if enabled:
        paths.check_updates_flag.parent.mkdir(parents=True, exist_ok=True)
        paths.check_updates_flag.write_bytes(f"ENABLED {CRLF}".encode("utf-8"))
    else:
        try:
            paths.check_updates_flag.unlink()
        except FileNotFoundError:
            pass


# --------------------------------------------------------------------------
# IPSet
# --------------------------------------------------------------------------
def ipset_status(paths: RepoPaths) -> str:
    """none / loaded / any — логика service.bat :ipset_switch_status."""
    try:
        raw = paths.ipset.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "none"
    lines = raw.splitlines()
    if len(lines) == 0:
        return "any"
    if C.IPSET_NONE_MARKER in raw:
        return "none"
    return "loaded"


def ipset_cycle(paths: RepoPaths) -> tuple[str | None, str]:
    """Следующий режим: loaded -> none -> any -> loaded. Возвращает (новый статус, сообщение).

    Если переключиться нельзя, статус None и в сообщении — причина.
    """
    status = ipset_status(paths)
    lst, bak = paths.ipset, paths.ipset_backup
    if status == "loaded":
        if bak.exists():
            bak.unlink()
        if lst.exists():
            os.replace(lst, bak)
        lst.write_bytes(f"{C.IPSET_NONE_MARKER}{CRLF}".encode("utf-8"))
        return "none", "IPSet: none — ни один адрес не попадает под фильтр."
    if status == "none":
        lst.write_bytes(b"")
        return "any", "IPSet: any — под фильтр попадает любой адрес."
    # any -> loaded
    if bak.exists():
        if lst.exists():
            lst.unlink()
        os.replace(bak, lst)
        return "loaded", "IPSet: loaded — адреса проверяются по списку ipset-all.txt."
    return None, ("Нет резервной копии списка, чтобы вернуть режим loaded. "
                  "Сначала обновите список: Сервис → «Обновить ipset-all.txt».")
