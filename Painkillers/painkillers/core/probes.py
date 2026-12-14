"""Лёгкие пробы для «Пинг средний» и «Ошибки».

Для адресов из utils/targets.txt измеряется время TCP-подключения (для
URL-целей — с TLS-рукопожатием и реальным SNI, поэтому блокировка DPI
проявляется как ошибка). Каждые несколько секунд пробуется небольшая порция
целей по кругу; ошибки считаются с момента запуска стратегии.
"""
from __future__ import annotations

import re
import socket
import ssl
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

_TARGET_RE = re.compile(r'^\s*(\w+)\s*=\s*"(.+)"\s*$')


@dataclass(frozen=True)
class Target:
    name: str
    host: str
    port: int
    tls: bool


def parse_targets(path: Path) -> list[Target]:
    """Тот же формат, что у test zapret.ps1: Имя = "https://хост" или "PING:1.2.3.4"."""
    targets: list[Target] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    for line in lines:
        m = _TARGET_RE.match(line)
        if not m:
            continue
        name, value = m.group(1), m.group(2).strip()
        if value.upper().startswith("PING:"):
            host = value.split(":", 1)[1].strip()
            if host:
                targets.append(Target(name, host, 443, False))
            continue
        url = re.sub(r"^https?://", "", value, flags=re.I)
        host = re.sub(r"/.*$", "", url)
        port = 443
        if ":" in host:
            host, _, p = host.partition(":")
            port = int(p) if p.isdigit() else 443
        scheme_http = value.lower().startswith("http://")
        if scheme_http and port == 443:
            port = 80
        if host:
            targets.append(Target(name, host, port, not scheme_http))
    if not targets:
        defaults = [("DiscordMain", "discord.com"), ("YouTubeWeb", "www.youtube.com"),
                    ("GoogleMain", "www.google.com"), ("CloudflareWeb", "www.cloudflare.com")]
        targets = [Target(n, h, 443, True) for n, h in defaults]
    return targets


def probe(t: Target, timeout: float = 2.5) -> float | None:
    """Время в мс или None при ошибке."""
    start = time.perf_counter()
    try:
        with socket.create_connection((t.host, t.port), timeout=timeout) as s:
            if t.tls:
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                s.settimeout(timeout)
                with ctx.wrap_socket(s, server_hostname=t.host):
                    pass
    except (OSError, ssl.SSLError, ValueError):
        return None
    return (time.perf_counter() - start) * 1000.0


class ProbeLoop:
    """Фоновый цикл проб. Безопасен для чтения из GUI-потока через snapshot()."""

    def __init__(self, targets: list[Target], interval: float = 4.0, batch: int = 4,
                 window: int = 24):
        self.targets = targets
        self.interval = interval
        self.batch = max(1, batch)
        self._samples: deque[float] = deque(maxlen=window)
        self._errors = 0
        self._total = 0
        self._lock = threading.Lock()
        self._cursor = 0
        self._active = threading.Event()
        self._stop = threading.Event()
        self.on_batch = None   # callback([(имя цели, мс|None)]) из потока проб
        self._thread = threading.Thread(target=self._run, daemon=True, name="probes")

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._active.set()

    def set_active(self, active: bool) -> None:
        if active:
            self._active.set()
        else:
            self._active.clear()

    def reset(self) -> None:
        with self._lock:
            self._samples.clear()
            self._errors = 0
            self._total = 0

    def add_errors(self, n: int) -> None:
        if n > 0:
            with self._lock:
                self._errors += n

    def snapshot(self) -> tuple[float | None, int, int]:
        """(средний пинг мс или None, число ошибок, число проб)."""
        with self._lock:
            avg = sum(self._samples) / len(self._samples) if self._samples else None
            return avg, self._errors, self._total

    def _next_batch(self) -> list[Target]:
        n = len(self.targets)
        if n == 0:
            return []
        out = [self.targets[(self._cursor + i) % n] for i in range(min(self.batch, n))]
        self._cursor = (self._cursor + self.batch) % n
        return out

    def _run(self) -> None:
        with ThreadPoolExecutor(max_workers=self.batch) as pool:
            while not self._stop.is_set():
                self._active.wait()
                if self._stop.is_set():
                    break
                batch = self._next_batch()
                results = list(pool.map(probe, batch))
                with self._lock:
                    for ms in results:
                        self._total += 1
                        if ms is None:
                            self._errors += 1
                        else:
                            self._samples.append(ms)
                cb = self.on_batch
                if cb and batch and not self._stop.is_set() and self._active.is_set():
                    try:
                        cb([(t.name, ms) for t, ms in zip(batch, results)])
                    except Exception:  # noqa: BLE001 - наблюдатель не должен ломать пробы
                        pass
                self._stop.wait(self.interval)
