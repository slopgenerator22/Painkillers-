"""Постоянная история тестов стратегий (SQLite, без Qt).

Что хранится для каждой проверенной стратегии: время, тип теста (standard / dpi), число
успешных и неудачных проверок, UNSUP, процент успеха, средняя задержка, длительность, итоговый
статус и исходный вывод тестера. Запись идёт транзакциями (WAL), повреждённый файл
сохраняется рядом под другим именем, после чего создаётся чистая база.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

SCHEMA_VERSION = 1
DEFAULT_LIMIT = 2000

STANDARD, DPI = "standard", "dpi"

# Статусы записи
OK, PARTIAL, FAILED, NO_START, INTERRUPTED, INCOMPLETE = (
    "ok", "partial", "failed", "no_start", "interrupted", "incomplete")

STATUS_TITLES = {
    OK: "успешно",
    PARTIAL: "частично",
    FAILED: "неудача",
    NO_START: "не запустилась",
    INTERRUPTED: "прервано",
    INCOMPLETE: "не завершено",
}
KIND_TITLES = {STANDARD: "Стандартный", DPI: "DPI"}


@dataclass
class TestRecord:
    __test__ = False  # не тест-класс для pytest

    strategy: str
    ts: float
    kind: str
    ok: int = 0
    bad: int = 0
    unsup: int | None = None
    success_pct: float | None = None
    latency: float | None = None
    duration: float | None = None
    status: str = OK
    run_id: str | None = None
    source: str = "live"
    extra: dict = field(default_factory=dict)
    raw: str | None = None
    id: int | None = None

    def __post_init__(self) -> None:
        if self.success_pct is None and self.status != NO_START:
            self.success_pct = calc_pct(self.ok, self.bad)

    @property
    def errors(self) -> int:
        return self.bad


def calc_pct(ok: int, bad: int) -> float | None:
    """Процент успеха; UNSUP в расчёт не входит. Нет проверок — None (а не 0)."""
    total = ok + bad
    return None if total <= 0 else ok * 100.0 / total


def classify(ok: int, bad: int, *, started: bool = True, interrupted: bool = False,
             incomplete: bool = False) -> str:
    if not started:
        return NO_START
    if interrupted:
        return INTERRUPTED
    if incomplete:
        return INCOMPLETE
    if ok > 0 and bad == 0:
        return OK
    if ok <= 0:
        return FAILED
    return PARTIAL


_COLUMNS = ("id, strategy, ts, kind, ok, bad, unsup, success_pct, latency, duration, status, "
            "run_id, source, extra")
_SORTABLE = {"ts", "strategy", "kind", "success_pct", "bad", "latency", "status", "ok", "duration"}


def _row(r) -> TestRecord:
    try:
        extra = json.loads(r[13]) if r[13] else {}
    except ValueError:
        extra = {}
    return TestRecord(id=r[0], strategy=r[1], ts=r[2], kind=r[3], ok=r[4], bad=r[5], unsup=r[6],
                      success_pct=r[7], latency=r[8], duration=r[9], status=r[10], run_id=r[11],
                      source=r[12], extra=extra if isinstance(extra, dict) else {})


class HistoryDB:
    """Потокобезопасная обёртка над SQLite-файлом истории."""

    def __init__(self, path: Path, limit: int = DEFAULT_LIMIT):
        self.path = Path(path)
        self.limit = max(10, int(limit))
        self._lock = threading.RLock()
        self.recovered_from: Path | None = None
        self._conn = self._connect()

    # ------------------------------------------------------------------ подключение
    def _open(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            row = conn.execute("PRAGMA quick_check").fetchone()
            if not row or row[0] != "ok":
                raise sqlite3.DatabaseError("quick_check failed")
            self._migrate(conn)
        except sqlite3.DatabaseError:
            conn.close()
            raise
        return conn

    def _connect(self) -> sqlite3.Connection:
        try:
            return self._open()
        except sqlite3.DatabaseError:
            backup = self.path.with_name(f"{self.path.name}.corrupt-{int(time.time())}")
            try:
                if self.path.exists():
                    self.path.replace(backup)
                    self.recovered_from = backup
                for suffix in ("-wal", "-shm"):
                    side = Path(str(self.path) + suffix)
                    if side.exists():
                        side.unlink()
            except OSError:
                pass
            return self._open()

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version < 1:
            with conn:
                conn.executescript("""
                    CREATE TABLE IF NOT EXISTS test_runs(
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      strategy TEXT NOT NULL,
                      ts REAL NOT NULL,
                      kind TEXT NOT NULL,
                      ok INTEGER NOT NULL DEFAULT 0,
                      bad INTEGER NOT NULL DEFAULT 0,
                      unsup INTEGER,
                      success_pct REAL,
                      latency REAL,
                      duration REAL,
                      status TEXT NOT NULL,
                      run_id TEXT,
                      source TEXT NOT NULL DEFAULT 'live',
                      extra TEXT,
                      raw TEXT
                    );
                    CREATE INDEX IF NOT EXISTS idx_runs_ts ON test_runs(ts);
                    CREATE INDEX IF NOT EXISTS idx_runs_strategy ON test_runs(strategy);
                    CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
                """)
                conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass

    # ------------------------------------------------------------------ запись
    def add(self, rec: TestRecord) -> int:
        if rec.success_pct is None:
            rec.success_pct = calc_pct(rec.ok, rec.bad)
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO test_runs(strategy, ts, kind, ok, bad, unsup, success_pct, latency,"
                " duration, status, run_id, source, extra, raw) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (rec.strategy, rec.ts, rec.kind, rec.ok, rec.bad, rec.unsup, rec.success_pct,
                 rec.latency, rec.duration, rec.status, rec.run_id, rec.source,
                 json.dumps(rec.extra, ensure_ascii=False) if rec.extra else None, rec.raw))
            rec.id = int(cur.lastrowid)
            self._prune_locked()
        return rec.id

    def _prune_locked(self) -> None:
        self._conn.execute(
            "DELETE FROM test_runs WHERE id IN (SELECT id FROM test_runs ORDER BY ts DESC, id DESC"
            " LIMIT -1 OFFSET ?)", (self.limit,))

    def set_limit(self, limit: int) -> None:
        self.limit = max(10, int(limit))
        with self._lock, self._conn:
            self._prune_locked()

    def update_run_extra(self, run_id: str, values: dict) -> None:
        """Дописывает поля в extra всех записей одного прогона (например, путь к отчёту)."""
        with self._lock, self._conn:
            for rid, raw in self._conn.execute(
                    "SELECT id, extra FROM test_runs WHERE run_id=?", (run_id,)).fetchall():
                try:
                    data = json.loads(raw) if raw else {}
                except ValueError:
                    data = {}
                data.update(values)
                self._conn.execute("UPDATE test_runs SET extra=? WHERE id=?",
                                   (json.dumps(data, ensure_ascii=False), rid))

    def delete(self, ids) -> int:
        ids = [int(i) for i in ids]
        if not ids:
            return 0
        with self._lock, self._conn:
            marks = ",".join("?" * len(ids))
            cur = self._conn.execute(f"DELETE FROM test_runs WHERE id IN ({marks})", ids)
            return cur.rowcount

    def clear(self) -> int:
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM test_runs")
            return cur.rowcount

    # ------------------------------------------------------------------ чтение
    def query(self, *, strategies=None, kind: str | None = None, since: float | None = None,
              until: float | None = None, statuses=None, order_by: str = "ts",
              descending: bool = True, limit: int | None = None) -> list[TestRecord]:
        where, args = [], []
        if strategies:
            names = list(strategies)
            where.append(f"strategy IN ({','.join('?' * len(names))})")
            args += names
        if kind:
            where.append("kind=?")
            args.append(kind)
        if since is not None:
            where.append("ts>=?")
            args.append(since)
        if until is not None:
            where.append("ts<=?")
            args.append(until)
        if statuses:
            sts = list(statuses)
            where.append(f"status IN ({','.join('?' * len(sts))})")
            args += sts
        col = order_by if order_by in _SORTABLE else "ts"
        sql = f"SELECT {_COLUMNS} FROM test_runs"
        if where:
            sql += " WHERE " + " AND ".join(where)
        # NULL всегда в конце, чтобы отсутствие данных не считалось нулём при сортировке
        sql += f" ORDER BY ({col} IS NULL), {col} {'DESC' if descending else 'ASC'}, id DESC"
        if limit:
            sql += f" LIMIT {int(limit)}"
        with self._lock:
            return [_row(r) for r in self._conn.execute(sql, args).fetchall()]

    def get(self, rec_id: int) -> tuple[TestRecord, str | None] | None:
        with self._lock:
            r = self._conn.execute(f"SELECT {_COLUMNS}, raw FROM test_runs WHERE id=?",
                                   (int(rec_id),)).fetchone()
        if not r:
            return None
        return _row(r), r[14]

    def count(self) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COUNT(*) FROM test_runs").fetchone()[0])

    def strategies(self) -> list[str]:
        with self._lock:
            return [r[0] for r in self._conn.execute(
                "SELECT DISTINCT strategy FROM test_runs ORDER BY strategy COLLATE NOCASE")]

    # ------------------------------------------------------------------ meta и миграция
    def get_meta(self, key: str, default: str | None = None) -> str | None:
        with self._lock:
            r = self._conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r[0] if r else default

    def set_meta(self, key: str, value: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("INSERT INTO meta(key, value) VALUES(?,?) "
                               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def migrate_from_config(self, results: dict | None) -> int:
        """Переносит «последние результаты» из config.json (по одному на стратегию).

        Выполняется один раз; сами данные в config.json не удаляются и не меняются.
        """
        if self.get_meta("migrated_config") == "1":
            return 0
        added = 0
        for name, r in (results or {}).items():
            if not isinstance(r, dict) or "ts" not in r:
                continue
            try:
                ts = float(r["ts"])
                ok, bad = int(r.get("ok", 0)), int(r.get("bad", 0))
            except (TypeError, ValueError):
                continue
            kind = r.get("kind") if r.get("kind") in (STANDARD, DPI) else STANDARD
            started = bool(r.get("started", True))
            with self._lock:
                dup = self._conn.execute(
                    "SELECT 1 FROM test_runs WHERE strategy=? AND ts=? AND kind=?",
                    (name, ts, kind)).fetchone()
            if dup:
                continue
            ping = r.get("ping")
            self.add(TestRecord(
                strategy=name, ts=ts, kind=kind, ok=ok, bad=bad,
                latency=float(ping) if isinstance(ping, (int, float)) else None,
                status=classify(ok, bad, started=started), source="migrated",
                extra={"migrated_from": "config.json"}))
            added += 1
        self.set_meta("migrated_config", "1")
        return added
