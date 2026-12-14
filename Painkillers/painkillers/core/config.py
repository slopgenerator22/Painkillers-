from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path


class Config:
    """Маленькое JSON-хранилище: выбранная стратегия, результаты тестов, путь к запрету."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self.data: dict = {}
        self.load()

    def load(self) -> None:
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(self.data, dict):
                self.data = {}
        except (OSError, ValueError):
            self.data = {}

    def save(self) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            try:
                tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(tmp, self.path)
            except OSError:
                pass

    def get(self, key: str, default=None):
        return self.data.get(key, default)

    def set(self, key: str, value) -> None:
        self.data[key] = value
        self.save()

    # --- результаты тестов -------------------------------------------------
    def results(self) -> dict:
        return self.data.setdefault("results", {})

    def record_result(self, strategy: str, *, ok: int, bad: int, ping: float | None,
                      kind: str, started: bool = True) -> None:
        self.results()[strategy] = {
            "ts": time.time(),
            "ok": ok,
            "bad": bad,
            "ping": ping,
            "kind": kind,
            "started": started,
        }
        self.save()
