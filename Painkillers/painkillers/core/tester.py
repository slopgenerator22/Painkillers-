"""Запуск штатного тестера запрета (utils/test zapret.ps1) и разбор его вывода.

Скрипт интерактивный (Read-Host): тип тестов, режим, список конфигов. GUI
подаёт ответы через stdin и в реальном времени разбирает вывод. Логику
тестирования сам GUI не реализует.
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
from dataclasses import dataclass, field
from typing import Callable

from .paths import RepoPaths
from .processes import kill_winws
from .util import LogFn, natural_key, null_log
from .winproc import CREATE_NO_WINDOW, decode, run

STANDARD, DPI = "standard", "dpi"


def script_config_files(paths: RepoPaths) -> list[str]:
    """Список конфигов в том порядке, в каком его строит сам скрипт:
    все *.bat, кроме service*, с естественной сортировкой."""
    try:
        names = [p.name for p in paths.root.iterdir()
                 if p.is_file() and p.suffix.lower() == ".bat"
                 and not p.name.lower().startswith("service")]
    except OSError:
        names = []
    return sorted(names, key=natural_key)


def build_inputs(kind: str, all_files: list[str], selected: list[str] | None) -> str:
    """Ответы на вопросы скрипта. selected=None → «All configs»."""
    lines = ["1" if kind == STANDARD else "2"]
    if not selected:
        lines.append("1")
    else:
        idx = sorted(all_files.index(n) + 1 for n in selected if n in all_files)
        lines.append("2")
        lines.append(",".join(str(i) for i in idx) if idx else "0")
    lines.append("")  # финальное «нажмите любую клавишу»
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# Разбор вывода
# --------------------------------------------------------------------------
@dataclass
class Event:
    kind: str                 # header|target|dpi|failed|analytics|best|saved|error|warn|prompt_loop
    data: dict = field(default_factory=dict)


_HEADER_RE = re.compile(r"\[(\d+)/(\d+)\]\s+(.+?\.bat)\s*$", re.I)
_TOKEN_RE = re.compile(r"(HTTP|TLS1\.2|TLS1\.3):(OK|ERROR|UNSUP|SSL)")
_PING_RE = re.compile(r"Ping:\s*(\d+)\s*ms|Ping:\s*(Timeout|n/a)", re.I)
_DPI_RE = re.compile(r"^\[([^\]]+)\]\s+code=(\S+).*\bstatus=(\w+)\s*$")
_AN_STD_RE = re.compile(
    r"^(.+?)\s+: HTTP OK:\s*(\d+), ERR:\s*(\d+), UNSUP:\s*(\d+), Ping OK:\s*(\d+), Fail:\s*(\d+)\s*$")
_AN_DPI_RE = re.compile(
    r"^(.+?)\s+: OK:\s*(\d+), FAIL:\s*(\d+), UNSUP:\s*(\d+), BLOCKED:\s*(\d+)\s*$")
_BEST_RE = re.compile(r"^Best strategy:\s*(.*)$")
_SAVED_RE = re.compile(r"Results saved to\s+(.+)$")


def parse_line(line: str) -> Event | None:
    s = line.rstrip()
    if not s.strip():
        return None
    m = _AN_STD_RE.match(s.strip())
    if m:
        return Event("analytics", dict(name=m.group(1), kind=STANDARD, ok=int(m.group(2)),
                                       bad=int(m.group(3)) + 0, unsup=int(m.group(4)),
                                       ping_ok=int(m.group(5)), ping_fail=int(m.group(6))))
    m = _AN_DPI_RE.match(s.strip())
    if m:
        return Event("analytics", dict(name=m.group(1), kind=DPI, ok=int(m.group(2)),
                                       bad=int(m.group(3)) + int(m.group(5)),
                                       unsup=int(m.group(4)), blocked=int(m.group(5))))
    m = _BEST_RE.match(s.strip())
    if m:
        return Event("best", dict(name=m.group(1).strip()))
    m = _SAVED_RE.search(s)
    if m:
        return Event("saved", dict(path=m.group(1).strip()))
    m = _HEADER_RE.search(s)
    if m and not s.strip().startswith(">"):
        return Event("header", dict(index=int(m.group(1)), total=int(m.group(2)),
                                    name=m.group(3)))
    if "Strategy failed to start" in s:
        return Event("failed")
    m = _DPI_RE.match(s.strip())
    if m:
        return Event("dpi", dict(label=m.group(1), code=m.group(2), status=m.group(3)))
    if "Ping:" in s and s.startswith("  ") and not s.strip().startswith(">"):
        tokens = _TOKEN_RE.findall(s)
        pm = _PING_RE.search(s)
        ping = int(pm.group(1)) if pm and pm.group(1) else None
        name = re.split(r"\s{2,}|Ping:", s.strip(), maxsplit=1)[0]
        return Event("target", dict(name=name, tokens=tokens, ping=ping,
                                    timeout=bool(pm and pm.group(2))))
    if "Incorrect input" in s or "Invalid input" in s:
        return Event("prompt_loop")
    if s.strip().startswith("[ERROR]"):
        return Event("error", dict(text=s.strip()))
    if s.strip().startswith("[WARN"):
        return Event("warn", dict(text=s.strip()))
    return None


# --------------------------------------------------------------------------
# Запуск
# --------------------------------------------------------------------------
class TestRun:
    """Один запуск тестера. start() — в рабочем потоке, cancel() — из любого."""

    def __init__(self, paths: RepoPaths, kind: str, selected: list[str] | None,
                 on_event: Callable[[Event], None], log: LogFn = null_log,
                 on_line: Callable[[str], None] | None = None):
        self.paths = paths
        self.kind = kind
        self.selected = selected
        self.on_event = on_event
        self.on_line = on_line   # каждая строка вывода (в потоке тестера) — для истории
        self.log = log
        self._proc: subprocess.Popen | None = None
        self._cancelled = False

    def run(self) -> int:
        files = script_config_files(self.paths)
        if not files:
            self.log("error", "В папке запрета нет .bat-стратегий для тестирования.")
            return 2
        inputs = build_inputs(self.kind, files, self.selected)
        env = dict(os.environ)
        env["NO_UPDATE_CHECK"] = "1"
        cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
               "-File", str(self.paths.test_ps1)]
        self.log("info", "Запуск тестера: utils\\test zapret.ps1")
        try:
            self._proc = subprocess.Popen(
                cmd, cwd=str(self.paths.root), env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW,
            )
        except OSError as e:
            self.log("error", f"Не удалось запустить PowerShell: {e}")
            return 127
        try:
            assert self._proc.stdin is not None and self._proc.stdout is not None
            self._proc.stdin.write(inputs.encode("utf-8"))
            self._proc.stdin.flush()
        except OSError:
            pass
        assert self._proc.stdout is not None
        for raw in iter(self._proc.stdout.readline, b""):
            line = decode(raw)
            ev = parse_line(line)
            if line.strip():
                self.log("cmd", line.rstrip())
                if self.on_line is not None:
                    try:
                        self.on_line(line.rstrip())
                    except Exception:  # noqa: BLE001 - запись истории не должна ломать тест
                        pass
            if ev is not None:
                if ev.kind == "prompt_loop":
                    self.log("error", "Тестер ждёт ввода, который GUI не смог подать. Остановка.")
                    self.cancel()
                    break
                self.on_event(ev)
        try:
            self._proc.stdin.close()  # type: ignore[union-attr]
        except OSError:
            pass
        rc = self._proc.wait()
        if self._cancelled:
            self._cleanup_after_cancel()
        return rc

    def cancel(self) -> None:
        self._cancelled = True
        p = self._proc
        if p and p.poll() is None:
            run(["taskkill", "/PID", str(p.pid), "/T", "/F"], quiet=True)

    def _cleanup_after_cancel(self) -> None:
        """После принудительной остановки скрипт не успевает выполнить finally —
        возвращаем ipset и гасим winws2 сами (как делает сам скрипт при сбое)."""
        kill_winws(self.log)
        try:
            if self.paths.ipset_test_backup.exists():
                os.replace(self.paths.ipset_test_backup, self.paths.ipset)
                self.log("info", "IPSet восстановлен после прерванных тестов.")
            if self.paths.ipset_flag_file.exists():
                self.paths.ipset_flag_file.unlink()
        except OSError as e:
            self.log("warn", f"Не удалось восстановить ipset: {e}")


def summarize(analytics: dict) -> tuple[int, int, float | None]:
    """(ok, bad, средний пинг) из событий analytics/target — для хранения в config."""
    return analytics.get("ok", 0), analytics.get("bad", 0), analytics.get("ping")
