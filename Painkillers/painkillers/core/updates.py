"""Проверка обновлений, hosts и ipset — как в service.bat."""
from __future__ import annotations

import os
import random
import re
import shutil
import subprocess
import tempfile
import urllib.request
import webbrowser
from dataclasses import dataclass
from pathlib import Path

from .batinfo import ServiceBatInfo
from .paths import RepoPaths
from .settings_files import ipset_status
from .util import IS_WIN, LogFn, null_log
from .winproc import CREATE_NO_WINDOW, run


def _version_tuple(v: str):
    return [int(x) if x.isdigit() else x for x in re.split(r"[.\-]", v.strip().lstrip("vV"))]


@dataclass
class UpdateResult:
    ok: bool                    # удалось ли получить версию
    local: str | None = None
    remote: str | None = None
    newer: bool = False
    release_url: str = ""
    download_url: str = ""


def check_updates(info: ServiceBatInfo, log: LogFn = null_log) -> UpdateResult:
    res = UpdateResult(False, local=info.version, release_url=info.release_url,
                       download_url=info.download_url)
    try:
        req = urllib.request.Request(info.version_url, headers={"Cache-Control": "no-cache"})
        with urllib.request.urlopen(req, timeout=5) as r:
            res.remote = r.read().decode("utf-8", errors="replace").strip()
    except Exception as e:  # noqa: BLE001
        log("warn", f"Не удалось получить последнюю версию: {e}. "
                    "Это не влияет на работу запрета.")
        return res
    res.ok = bool(res.remote)
    res.newer = bool(res.remote) and res.remote != (info.version or "")
    if res.newer:
        log("warn", f"Доступна новая версия: {res.remote} (установлена {info.version}). "
                    f"Страница релиза: {info.release_url}{res.remote}")
    else:
        log("ok", f"Установлена последняя версия: {info.version}")
    return res


def parse_version(v: str) -> tuple:
    """'v1.2.3' -> (1, 2, 3); нечисловые части сравниваются как строки после чисел."""
    parts = []
    for x in re.split(r"[.\-+]", (v or "").strip().lstrip("vV")):
        parts.append((0, int(x), "") if x.isdigit() else (1, 0, x))
    return tuple(parts)


def is_newer(remote: str, local: str) -> bool:
    if not (remote or "").strip():
        return False
    try:
        return parse_version(remote) > parse_version(local)
    except Exception:  # noqa: BLE001
        return False


def check_app_update(repo: str, current: str, log: LogFn = null_log) -> str | None:
    """Последняя опубликованная версия Painkillers на GitHub (если новее текущей), иначе None."""
    import json
    try:
        req = urllib.request.Request(
            f"https://api.github.com/repos/{repo}/releases/latest",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "Painkillers"})
        with urllib.request.urlopen(req, timeout=6) as r:
            tag = str(json.loads(r.read().decode("utf-8", errors="replace")).get("tag_name", ""))
    except Exception as e:  # noqa: BLE001
        log("info", f"Проверка версии Painkillers не удалась: {e}")
        return None
    return tag if tag and is_newer(tag, current) else None


def open_download_page(info: ServiceBatInfo) -> None:
    webbrowser.open(info.download_url)


def download(url: str, dest: Path, log: LogFn = null_log, *, cache_buster: bool = False) -> bool:
    """Скачивает файл. Сначала curl.exe с теми же ключами, что в service.bat, затем urllib."""
    if cache_buster:
        url = f"{url}?t={random.randint(0, 2**31)}{random.randint(0, 2**31)}"
    tmp = Path(tempfile.gettempdir()) / f"painkillers_{os.getpid()}_{dest.name}.part"
    try:
        curl = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "curl.exe"
        ok = False
        if IS_WIN and curl.exists():
            rc, out = run([str(curl), "--version"], quiet=True, timeout=15)
            flag = "--ssl-no-revoke" if "libcurl/7" in out else "--ssl-revoke-best-effort"
            rc, _ = run([str(curl), flag, "-L", "-f", "-s", "-S", "-o", str(tmp), url],
                        log=log, timeout=120)
            ok = rc == 0 and tmp.exists()
        if not ok:
            with urllib.request.urlopen(url, timeout=30) as r, open(tmp, "wb") as f:
                shutil.copyfileobj(r, f)
            ok = tmp.exists()
        if not ok:
            return False
        os.replace(tmp, dest)
        return True
    except Exception as e:  # noqa: BLE001
        log("error", f"Ошибка загрузки: {e}")
        return False
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def update_ipset(paths: RepoPaths, info: ServiceBatInfo, log: LogFn = null_log) -> bool:
    status = ipset_status(paths)
    if status != "loaded":
        log("warn", f"Успешное обновление переведёт IPSet из режима «{status}» в «loaded».")
    log("info", "Обновление ipset-all.txt…")
    if download(info.ipset_url, paths.ipset, log):
        log("ok", "ipset-all.txt обновлён.")
        return True
    log("error", "Не удалось скачать ipset-all.txt (список не изменён).")
    return False


def update_hosts(info: ServiceBatInfo, log: LogFn = null_log) -> str:
    """Порт :hosts_update. Возвращает: 'uptodate' | 'manual' | 'failed'.

    Как и service.bat, файл hosts автоматически не меняется: при расхождении
    открываются Блокнот со свежим содержимым и Проводник с файлом hosts.
    """
    hosts = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/drivers/etc/hosts"
    temp = Path(os.environ.get("TEMP", tempfile.gettempdir())) / "zapret_hosts.txt"
    log("info", "Проверка файла hosts…")
    try:
        temp.unlink()
    except OSError:
        pass
    if not download(info.hosts_url, temp, log, cache_buster=True):
        log("error", "Не удалось скачать hosts из репозитория.")
        log("warn", f"Скопируйте содержимое вручную: {info.hosts_url}")
        return "failed"

    lines = [l for l in temp.read_text(encoding="utf-8-sig", errors="replace").splitlines() if l]
    if not lines:
        log("error", "Скачанный hosts пуст.")
        return "failed"
    first, last = lines[0], lines[-1]
    try:
        current = hosts.read_text(encoding="utf-8", errors="replace")
    except OSError:
        current = ""
    need = False
    if first not in current:
        log("info", "Первая строка из репозитория не найдена в hosts.")
        need = True
    if last not in current:
        log("info", "Последняя строка из репозитория не найдена в hosts.")
        need = True
    if not need:
        log("ok", "Файл hosts актуален.")
        try:
            temp.unlink()
        except OSError:
            pass
        return "uptodate"
    log("warn", "Файл hosts нужно обновить. Скопируйте содержимое открывшегося файла "
                "в hosts вручную (редактор — от имени администратора).")
    if IS_WIN:
        subprocess.Popen(["notepad", str(temp)], creationflags=CREATE_NO_WINDOW)
        subprocess.Popen(["explorer", f"/select,{hosts}"])
    return "manual"
