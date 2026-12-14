"""Собирает результаты одного запуска тестера в историю (без Qt).

Работает на потоке тестера: получает каждую строку вывода, разбирает её тем же парсером, что
и интерфейс, копит сырой вывод по каждой стратегии и записывает итог, когда он известен.
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable

from . import history as H
from .history import HistoryDB, TestRecord
from .tester import Event, parse_line

MAX_RAW_LINES = 600


@dataclass
class _Block:
    name: str
    start: float
    end: float | None = None
    ok: int = 0
    bad: int = 0
    unsup: int = 0
    pings: list[float] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    started: bool = True
    done: bool = False

    @property
    def checks(self) -> int:
        return self.ok + self.bad + self.unsup


class RunRecorder:
    def __init__(self, db: HistoryDB, kind: str, now: Callable[[], float] = time.time,
                 on_record: Callable[[TestRecord], None] | None = None):
        self.db = db
        self.kind = kind
        self._now = now
        self._on_record = on_record
        self.run_id = f"{int(now())}-{uuid.uuid4().hex[:6]}"
        self.best: str | None = None
        self.report_path: str | None = None
        self.records: list[TestRecord] = []
        self._blocks: dict[str, _Block] = {}
        self._cur: _Block | None = None
        self._analytics_started: float | None = None
        self._an_lines: dict[str, str] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ вход
    def on_line(self, line: str) -> None:
        with self._lock:
            self._on_line(line)

    def _on_line(self, line: str) -> None:
        ev = parse_line(line)
        if ev is not None and ev.kind == "analytics":
            self._an_lines[ev.data["name"].removesuffix(".bat")] = line.strip()
        # начало нового блока и блок итогов обрабатываем до записи строки: строка им принадлежит
        early = ev is not None and ev.kind in ("header", "analytics")
        if early:
            self._on_event(ev)
        if (self._cur is not None and not self._cur.done and self._analytics_started is None
                and line.strip() and len(self._cur.lines) < MAX_RAW_LINES):
            self._cur.lines.append(line.rstrip())
        if ev is not None and not early:
            self._on_event(ev)

    # ------------------------------------------------------------------ события
    def _on_event(self, ev: Event) -> None:
        d, k = ev.data, ev.kind
        now = self._now()
        if k == "header":
            self._close_current(now)
            name = d["name"].removesuffix(".bat")
            blk = _Block(name, now)
            self._blocks[name] = blk
            self._cur = blk
        elif k == "target" and self._cur is not None:
            for _t, res in d.get("tokens", []):
                if res == "OK":
                    self._cur.ok += 1
                elif res in ("ERROR", "SSL"):
                    self._cur.bad += 1
                elif res == "UNSUP":
                    self._cur.unsup += 1
            if d.get("timeout"):
                self._cur.bad += 1
            if d.get("ping") is not None:
                self._cur.pings.append(float(d["ping"]))
        elif k == "failed" and self._cur is not None:
            self._cur.started = False
            self._close_current(now)
            self._finalize(self._cur, status=H.NO_START)
        elif k == "analytics":
            if self._analytics_started is None:
                self._analytics_started = now
                self._close_current(now)
            self._from_analytics(d)
        elif k == "best":
            self.best = d["name"].removesuffix(".bat") or None
        elif k == "saved":
            self.report_path = d["path"]

    def _close_current(self, now: float) -> None:
        if self._cur is not None and self._cur.end is None:
            self._cur.end = now

    def _from_analytics(self, d: dict) -> None:
        name = d["name"].removesuffix(".bat")
        blk = self._blocks.get(name)
        if blk is None:  # анализ без строк проверки (например, тестер изменил формат)
            blk = _Block(name, self._analytics_started or self._now())
            blk.end = blk.start
            self._blocks[name] = blk
        if blk.done:
            return
        if d["kind"] == H.STANDARD:
            ok = d["ok"] + d.get("ping_ok", 0)
            bad = d["bad"] + d.get("ping_fail", 0)
            extra = {"http_ok": d["ok"], "http_err": d["bad"], "ping_ok": d.get("ping_ok"),
                     "ping_fail": d.get("ping_fail")}
        else:
            ok, bad = d["ok"], d["bad"]
            extra = {"blocked": d.get("blocked"), "fail": d["bad"] - (d.get("blocked") or 0)}
        raw_tail = self._an_lines.get(name)
        status = H.classify(ok, bad, started=blk.started)
        self._finalize(blk, status=status, kind=d["kind"], ok=ok, bad=bad, unsup=d.get("unsup"),
                       extra=extra, analytics_line=raw_tail)

    # ------------------------------------------------------------------ запись
    def _finalize(self, blk: _Block, *, status: str, kind: str | None = None,
                  ok: int | None = None, bad: int | None = None, unsup: int | None = None,
                  extra: dict | None = None, analytics_line: str | None = None) -> None:
        if blk.done:
            return
        blk.done = True
        ok = blk.ok if ok is None else ok
        bad = blk.bad if bad is None else bad
        unsup = blk.unsup if unsup is None else unsup
        end = blk.end if blk.end is not None else self._now()
        raw = "\n".join(blk.lines)
        if analytics_line:
            raw += "\n\n--- итог тестера ---\n" + analytics_line
        rec = TestRecord(
            strategy=blk.name, ts=blk.start, kind=kind or self.kind, ok=ok, bad=bad, unsup=unsup,
            latency=(sum(blk.pings) / len(blk.pings)) if blk.pings else None,
            duration=max(0.0, end - blk.start), status=status, run_id=self.run_id,
            extra=extra or {}, raw=raw or None)
        try:
            self.db.add(rec)
        except Exception:  # noqa: BLE001 - история не должна ломать тест
            return
        self.records.append(rec)
        if self._on_record:
            try:
                self._on_record(rec)
            except Exception:  # noqa: BLE001
                pass

    def finish(self, cancelled: bool) -> list[TestRecord]:
        """Вызывается по завершении тестера: сохраняет то, что успели проверить."""
        with self._lock:
            now = self._now()
            self._close_current(now)
            for blk in self._blocks.values():
                if blk.done:
                    continue
                if blk.checks > 0:
                    self._finalize(blk, status=H.classify(blk.ok, blk.bad, interrupted=cancelled,
                                                          incomplete=not cancelled))
            if self.report_path and self.records:
                try:
                    self.db.update_run_extra(self.run_id, {"report": self.report_path})
                except Exception:  # noqa: BLE001
                    pass
            return list(self.records)

    # ------------------------------------------------------------------ итоги прогона
    def summary(self) -> dict:
        recs = self.records
        ok_runs = [r for r in recs if r.status == H.OK]
        return {"total": len(recs), "ok": len(ok_runs), "best": self.best,
                "all_failed": bool(recs) and all(r.status in (H.FAILED, H.NO_START) for r in recs),
                "run_id": self.run_id}
