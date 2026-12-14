"""Читает service.bat как источник правды.

Нужные значения (версия, URL, таблица режимов YouTube WS и шаблон его
профиля) берутся прямо из service.bat, поэтому при обновлении запрета GUI
подхватывает новые режимы без правки кода. Если разобрать файл не удалось,
используются значения по умолчанию, совпадающие с версией 2.0.0.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import constants as C

_SET_RE = re.compile(r'^\s*set\s+"([^=\s][^=]*)=(.*)"\s*$', re.I)
_MODE_RE = re.compile(r"^\s*call\s+:youtube_ws_mode\s+(\S+)(.*)$", re.I)
_QUOTED_RE = re.compile(r'"([^"]*)"')


@dataclass(frozen=True)
class WsMode:
    name: str
    actions: str = ""
    extra: str = ""


FALLBACK_WS_MODES = [
    WsMode("disabled"),
    WsMode(
        "ws-fake",
        "--lua-desync=fake:blob=gz:tcp_seq=-10000:tcp_ack=-66000:ip_id=zero:repeats=5 "
        "--lua-desync=multidisorder:pos=1,midsld:ip_id=zero",
        "--blob=gz:0x00000000",
    ),
    WsMode("ws-disorder", "--lua-desync=multidisorder:pos=1,midsld-1:ip_id=zero"),
    WsMode(
        "ws-disorder2",
        "--lua-desync=multidisorder:pos=1,sld+2,midsld+2,endhost-3:ip_id=zero",
    ),
]

FALLBACK_WS_OPTIONS = (
    '--wf-tcp-empty=1 --ipcache-hostname=1 --lua-init=@"..\\lua\\wssize-compensate.lua" '
    '--lua-init=@"..\\lua\\wssize-retry.lua"'
)
FALLBACK_WS_PROFILE = (
    "--name=GooglevideoWS --filter-tcp=443 --hostlist-domains=googlevideo.com --payload=all "
    "--in-range=-s1 --lua-desync=wssize_first_retry --lua-desync=wssize_compensate "
    "--in-range=x --lua-desync=wssize:wsize=1:scale=1 --payload=tls_client_hello "
    "%YoutubeWSActions% --new"
)


@dataclass
class ServiceBatInfo:
    version: str | None = None
    ws_modes: list[WsMode] = field(default_factory=lambda: list(FALLBACK_WS_MODES))
    ws_options: str = FALLBACK_WS_OPTIONS
    ws_profile: str = FALLBACK_WS_PROFILE
    version_url: str = C.DEFAULT_VERSION_URL
    release_url: str = C.DEFAULT_RELEASE_URL
    download_url: str = C.DEFAULT_DOWNLOAD_URL
    ipset_url: str = C.DEFAULT_IPSET_URL
    hosts_url: str = C.DEFAULT_HOSTS_URL
    warnings: list[str] = field(default_factory=list)

    def ws_mode_names(self) -> list[str]:
        return [m.name for m in self.ws_modes]

    def ws_mode(self, name: str) -> WsMode | None:
        for m in self.ws_modes:
            if m.name.lower() == name.lower():
                return m
        return None

    @classmethod
    def load(cls, service_bat: Path, version_txt: Path | None = None) -> "ServiceBatInfo":
        info = cls()
        try:
            text = service_bat.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            info.warnings.append(f"Не удалось прочитать service.bat: {e}")
            text = ""

        sets: dict[str, str] = {}
        modes: list[WsMode] = []
        for line in text.splitlines():
            m = _SET_RE.match(line)
            if m:
                key, val = m.group(1).strip(), m.group(2)
                if val and key.lower() not in sets:
                    sets[key.lower()] = val
                continue
            m = _MODE_RE.match(line)
            if m:
                quoted = _QUOTED_RE.findall(m.group(2))
                modes.append(
                    WsMode(
                        m.group(1),
                        quoted[0] if len(quoted) > 0 else "",
                        quoted[1] if len(quoted) > 1 else "",
                    )
                )

        info.version = sets.get("local_version")
        if not info.version and version_txt is not None:
            try:
                info.version = version_txt.read_text(encoding="utf-8").strip() or None
            except OSError:
                pass

        def pick(key: str, attr: str) -> None:
            if key in sets:
                setattr(info, attr, sets[key])

        pick("github_version_url", "version_url")
        pick("github_release_url", "release_url")
        pick("github_download_url", "download_url")
        pick("url", "ipset_url")
        pick("hostsurl", "hosts_url")

        if modes:
            info.ws_modes = modes
        elif text:
            info.warnings.append("Таблица режимов YouTube WS не найдена в service.bat — "
                                 "использованы значения по умолчанию.")

        opts = sets.get("youtubewsoptions")
        prof = sets.get("youtubewsprofile")
        # В service.bat встречаются присваивания с подстановкой другой переменной
        # (…%YoutubeWSOptions% %YoutubeWSExtra%); настоящий шаблон — без неё.
        if opts and "%youtubewsoptions%" not in opts.lower():
            info.ws_options = opts
        elif text:
            info.warnings.append("Шаблон YoutubeWSOptions не найден — использован по умолчанию.")
        if prof and "%youtubewsactions%" in prof.lower():
            info.ws_profile = prof
        elif text:
            info.warnings.append("Шаблон YoutubeWSProfile не найден — использован по умолчанию.")
        return info
