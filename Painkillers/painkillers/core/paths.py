from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path


def app_dir() -> Path:
    """Папка, где лежит Painkillers.exe (или корень проекта при запуске из исходников)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def resource_dir() -> Path:
    """Папка с ресурсами (assets/). В onefile-сборке это распакованный _MEIPASS."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", app_dir()))
    return Path(__file__).resolve().parents[2]


def user_data_dir() -> Path:
    """Куда складывать config.json и журнал."""
    base = os.environ.get("LOCALAPPDATA")
    if base:
        p = Path(base) / "Painkillers"
    else:
        p = Path.home() / ".painkillers"
    try:
        p.mkdir(parents=True, exist_ok=True)
        return p
    except OSError:
        return app_dir()


def is_repo(p: Path) -> bool:
    try:
        return (p / "service.bat").is_file() and (p / "bin").is_dir()
    except OSError:
        return False


def _subdirs(p: Path) -> list[Path]:
    try:
        dirs = [d for d in p.iterdir() if d.is_dir() and not d.name.startswith(".")]
    except OSError:
        return []
    # папки со словом zapret — первыми
    return sorted(dirs, key=lambda d: ("zapret" not in d.name.lower(), d.name.lower()))


def find_repo(override: str | None = None) -> Path | None:
    """Ищет распакованный репозиторий относительно расположения приложения.

    Порядок: явный путь -> переменная PAINKILLERS_ROOT -> сама папка приложения
    -> её подпапки (в т.ч. вложенный архив «папка в папке») -> родитель и
    соседние папки.
    """
    candidates: list[Path] = []
    if override:
        candidates.append(Path(override))
    env = os.environ.get("PAINKILLERS_ROOT")
    if env:
        candidates.append(Path(env))

    base = app_dir()
    candidates.append(base)
    for d in _subdirs(base):
        candidates.append(d)
        candidates.extend(_subdirs(d))
    candidates.append(base.parent)
    for d in _subdirs(base.parent):
        candidates.append(d)

    seen: set[Path] = set()
    for c in candidates:
        try:
            c = c.resolve()
        except OSError:
            continue
        if c in seen:
            continue
        seen.add(c)
        if is_repo(c):
            return c
    return None


@dataclass(frozen=True)
class RepoPaths:
    root: Path

    @property
    def bin(self) -> Path:
        return self.root / "bin"

    @property
    def lists(self) -> Path:
        return self.root / "lists"

    @property
    def utils(self) -> Path:
        return self.root / "utils"

    @property
    def lua(self) -> Path:
        return self.root / "lua"

    @property
    def service_bat(self) -> Path:
        return self.root / "service.bat"

    @property
    def winws2(self) -> Path:
        return self.bin / "winws2.exe"

    @property
    def targets(self) -> Path:
        return self.utils / "targets.txt"

    @property
    def test_ps1(self) -> Path:
        return self.utils / "test zapret.ps1"

    @property
    def test_results_dir(self) -> Path:
        return self.utils / "test results"

    @property
    def check_updates_flag(self) -> Path:
        return self.utils / "check_updates.enabled"

    @property
    def game_flag(self) -> Path:
        return self.utils / "game_filter.enabled"

    @property
    def ytws_flag(self) -> Path:
        return self.utils / "youtube_ws.enabled"

    @property
    def ipset(self) -> Path:
        return self.lists / "ipset-all.txt"

    @property
    def ipset_backup(self) -> Path:
        return self.lists / "ipset-all.txt.backup"

    @property
    def version_txt(self) -> Path:
        return self.root / ".service" / "version.txt"

    @property
    def ipset_flag_file(self) -> Path:
        """Флаг, который ставит test zapret.ps1 при переключении ipset."""
        return self.root / "ipset_switched.flag"

    @property
    def ipset_test_backup(self) -> Path:
        return self.lists / "ipset-all.test-backup.txt"

    def windivert_sys_present(self) -> bool:
        try:
            return any(self.bin.glob("*.sys"))
        except OSError:
            return False
