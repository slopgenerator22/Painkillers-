"""Учёт реальной работы запрета (процесс winws2 / служба zapret) и история сессий. Без Qt.

Источник правды — состояние процессов и службы, которое Painkillers уже опрашивает; состояние
окна не учитывается. Сессии хранятся в SQLite, во время работы раз в ~30 с обновляется
«last_seen», поэтому после аварийного завершения Painkillers, перезагрузки или потери питания
можно восстановить время последнего подтверждённого состояния. Причину остановки никогда не
выдумываем: если её нельзя определить — «причина неизвестна».
"""
from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

HEARTBEAT = 30.0
MAX_SESSIONS = 5000

# причины завершения
MANUAL_STOP, UNEXPECTED, WIN_SHUTDOWN, START_FAILURE, UNKNOWN = (
    "manual_stop", "unexpected", "windows_shutdown", "start_failure", "unknown")
END_TITLES = {
    MANUAL_STOP: "ручная остановка",
    UNEXPECTED: "непредвиденное завершение",
    WIN_SHUTDOWN: "завершение Windows",
    START_FAILURE: "сбой запуска",
    UNKNOWN: "причина неизвестна",
    None: "работает",
}
# способ запуска
S_MANUAL, S_SERVICE, S_EXTERNAL, S_DETECTED = "manual", "service", "external", "detected"
START_TITLES = {S_MANUAL: "ручной запуск", S_SERVICE: "автозапуск службы",
                S_EXTERNAL: "запущено вне Painkillers", S_DETECTED: "уже работало при открытии"}

PERIOD_SECONDS = {"24h": 86400.0, "7d": 7 * 86400.0, "30d": 30 * 86400.0}


@dataclass
class Session:
    id: int
    start: float
    end: float | None
    strategy: str | None
    mode: str                # process | service
    start_kind: str
    end_reason: str | None
    last_seen: float
    ident: str = ""
    hint: str | None = None
    message: str | None = None

    def duration(self, now: float) -> float:
        return max(0.0, (self.end if self.end is not None else now) - self.start)

    @property
    def counted(self) -> bool:
        """Сбой запуска — событие, а не время работы."""
        return self.end_reason != START_FAILURE


_COLS = "id,start,end,strategy,mode,start_kind,end_reason,last_seen,ident,hint,message"


def _row(r) -> Session:
    return Session(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8] or "", r[9], r[10])


class SessionDB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self.recovered_from: Path | None = None
        self._conn = self._connect()

    def _open(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10)
        try:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            row = c.execute("PRAGMA quick_check").fetchone()
            if not row or row[0] != "ok":
                raise sqlite3.DatabaseError("quick_check failed")
            c.execute("""CREATE TABLE IF NOT EXISTS sessions(
                id INTEGER PRIMARY KEY AUTOINCREMENT, start REAL NOT NULL, end REAL,
                strategy TEXT, mode TEXT NOT NULL DEFAULT 'process',
                start_kind TEXT NOT NULL DEFAULT 'external', end_reason TEXT,
                last_seen REAL NOT NULL, ident TEXT, hint TEXT, message TEXT)""")
            c.execute("CREATE INDEX IF NOT EXISTS ix_sessions_start ON sessions(start)")
            c.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
            c.commit()
        except sqlite3.DatabaseError:
            c.close()
            raise
        return c

    def _connect(self) -> sqlite3.Connection:
        try:
            return self._open()
        except sqlite3.DatabaseError:
            try:
                if self.path.exists():
                    backup = self.path.with_name(f"{self.path.name}.corrupt-{int(time.time())}")
                    self.path.replace(backup)
                    self.recovered_from = backup
                for suf in ("-wal", "-shm"):
                    side = Path(str(self.path) + suf)
                    if side.exists():
                        side.unlink()
            except OSError:
                pass
            return self._open()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.commit()
                self._conn.close()
            except sqlite3.Error:
                pass

    def get_meta(self, key: str, default: str | None = None) -> str | None:
        with self._lock:
            r = self._conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
            return r[0] if r else default

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)", (key, value))
            self._conn.commit()

    def add(self, s: Session) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO sessions(start,end,strategy,mode,start_kind,end_reason,last_seen,ident,"
                "hint,message) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (s.start, s.end, s.strategy, s.mode, s.start_kind, s.end_reason, s.last_seen,
                 s.ident, s.hint, s.message))
            self._conn.execute(
                "DELETE FROM sessions WHERE end IS NOT NULL AND id NOT IN "
                "(SELECT id FROM sessions ORDER BY start DESC LIMIT ?)", (MAX_SESSIONS,))
            self._conn.commit()
            return int(cur.lastrowid)

    def touch(self, sid: int, ts: float, ident: str | None = None, strategy: str | None = None) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE sessions SET last_seen=?, ident=COALESCE(?,ident), "
                "strategy=COALESCE(strategy,?) WHERE id=? AND end IS NULL", (ts, ident, strategy, sid))
            self._conn.commit()

    def close_session(self, sid: int, end: float, reason: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE sessions SET end=MAX(start,?), end_reason=?, last_seen=MAX(last_seen,?) "
                "WHERE id=? AND end IS NULL", (end, reason, end, sid))
            self._conn.commit()

    def set_hint_open(self, hint: str) -> None:
        with self._lock:
            self._conn.execute("UPDATE sessions SET hint=? WHERE end IS NULL", (hint,))
            self._conn.commit()

    def open_sessions(self) -> list[Session]:
        with self._lock:
            return [_row(r) for r in self._conn.execute(
                f"SELECT {_COLS} FROM sessions WHERE end IS NULL ORDER BY start DESC").fetchall()]

    def sessions(self, since: float | None = None, limit: int | None = None) -> list[Session]:
        """Сессии, пересекающиеся с окном [since, ∞), новые первыми."""
        sql = f"SELECT {_COLS} FROM sessions"
        args: list = []
        if since is not None:
            sql += " WHERE (end IS NULL OR end>=?)"
            args.append(since)
        sql += " ORDER BY start DESC, id DESC"
        if limit:
            sql += f" LIMIT {int(limit)}"
        with self._lock:
            return [_row(r) for r in self._conn.execute(sql, args).fetchall()]

    def get(self, sid: int) -> Session | None:
        with self._lock:
            r = self._conn.execute(f"SELECT {_COLS} FROM sessions WHERE id=?", (sid,)).fetchone()
            return _row(r) if r else None

    def clear(self) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM sessions WHERE end IS NOT NULL")
            self._conn.commit()
            return cur.rowcount


def _parse_ident(ident: str) -> set[str]:
    return {x for x in ident.split(";") if x}


def make_ident(procs: list[tuple[int, float]], service_running: bool) -> str:
    parts = [f"p{pid}@{int(ct)}" for pid, ct in procs]
    if service_running and not parts:
        parts.append("svc")
    return ";".join(sorted(parts))


class SessionTracker:
    """Превращает наблюдения (из опроса процессов/службы) в сессии без дублей."""

    def __init__(self, db: SessionDB, boot_time: float | None = None,
                 now: float | None = None):
        self.db = db
        self.boot_time = boot_time
        self.current: Session | None = None
        self.shutdown_flag = False
        self._recovered = False
        self._last_hb = 0.0
        if db.get_meta("tracking_since") is None:
            db.set_meta("tracking_since", repr(now if now is not None else time.time()))

    @property
    def tracking_since(self) -> float:
        try:
            return float(self.db.get_meta("tracking_since") or time.time())
        except ValueError:
            return time.time()

    # --- внешние сигналы ------------------------------------------------------
    def mark_windows_shutdown(self) -> None:
        """Windows завершает сеанс/выключается: запоминаем, чтобы объяснить остановку запрета."""
        self.shutdown_flag = True
        try:
            self.db.set_hint_open(WIN_SHUTDOWN)
        except sqlite3.Error:
            pass

    def record_start_failure(self, strategy: str | None, message: str, now: float) -> None:
        self.db.add(Session(0, now, now, strategy, "process", S_MANUAL, START_FAILURE, now,
                            message=(message or "")[:500]))

    def pause(self, now: float, reason: str = MANUAL_STOP) -> None:
        """Тесты сами запускают/останавливают winws2 — эти запуски не считаем сессиями."""
        if self.current is not None:
            self.db.close_session(self.current.id, now, reason)
            self.current = None

    # --- основное наблюдение -----------------------------------------------------
    def observe(self, now: float, procs: list[tuple[int, float]], service_running: bool,
                strategy: str | None, expected: bool) -> None:
        active = bool(procs) or service_running
        ident = make_ident(procs, service_running)
        if not self._recovered:
            self._recovered = True
            self._recover(now, active, ident, procs, service_running, strategy)
            return
        cur = self.current
        if cur is None:
            if active:
                self._open(now, ident, procs, service_running, strategy,
                           S_MANUAL if expected else (S_SERVICE if service_running else S_EXTERNAL))
            return
        if not active:
            self.db.close_session(cur.id, now, self._end_reason(expected, unexpected=UNEXPECTED))
            self.current = None
            return
        if not (_parse_ident(ident) & _parse_ident(cur.ident)):
            # другой процесс/служба: старый ушёл, новый появился между опросами (перезапуск)
            self.db.close_session(cur.id, now, self._end_reason(expected, unexpected=UNKNOWN))
            self.current = None
            self._open(now, ident, procs, service_running, strategy,
                       S_MANUAL if expected else (S_SERVICE if service_running else S_EXTERNAL))
            return
        if now - self._last_hb >= HEARTBEAT or ident != cur.ident:
            self.db.touch(cur.id, now, ident, strategy)
            cur.ident, cur.last_seen = ident, now
            if cur.strategy is None and strategy:
                cur.strategy = strategy
            self._last_hb = now

    def _end_reason(self, expected: bool, unexpected: str) -> str:
        if expected:
            return MANUAL_STOP
        if self.shutdown_flag:
            return WIN_SHUTDOWN
        return unexpected

    def _start_ts(self, now: float, procs) -> float:
        if procs:
            return min(now, min(ct for _, ct in procs))
        return now

    def _open(self, now, ident, procs, service_running, strategy, kind) -> None:
        s = Session(0, self._start_ts(now, procs), None, strategy,
                    "service" if service_running else "process", kind, None, now, ident)
        s.id = self.db.add(s)
        self.current = s
        self._last_hb = now

    def _recover(self, now, active, ident, procs, service_running, strategy) -> None:
        """Первое наблюдение после запуска Painkillers: достраиваем состояние из БД."""
        opens = self.db.open_sessions()
        keep: Session | None = None
        for o in opens:                       # новейшая первой
            same = active and keep is None and bool(_parse_ident(ident) & _parse_ident(o.ident))
            if same:
                keep = o
                continue
            reason = WIN_SHUTDOWN if o.hint == WIN_SHUTDOWN else UNKNOWN
            self.db.close_session(o.id, o.last_seen, reason)   # конец = последнее подтверждённое время
        if keep is not None:
            self.current = keep
            self.db.touch(keep.id, now, ident, strategy)
            keep.ident, keep.last_seen = ident, now
            self._last_hb = now
        elif active:
            kind = S_DETECTED
            start = self._start_ts(now, procs)
            if (service_running and self.boot_time and self.boot_time - 5 <= start
                    <= self.boot_time + 900):
                kind = S_SERVICE
            self._open(now, ident, procs, service_running, strategy, kind)

    # --- статистика ----------------------------------------------------------------
    def stats(self, now: float) -> dict:
        return compute_stats(self.db.sessions(), now, self.tracking_since)


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def compute_stats(sessions: list[Session], now: float, tracking_since: float) -> dict:
    counted = [s for s in sessions if s.counted]
    cur = next((s for s in counted if s.end is None), None)

    def window(span: float) -> float:
        w0 = now - span
        return sum(_overlap(s.start, s.end if s.end is not None else now, w0, now) for s in counted)

    durs = [s.duration(now) for s in counted]
    return {
        "current": cur.duration(now) if cur else None,
        "current_strategy": cur.strategy if cur else None,
        "24h": window(86400.0), "7d": window(7 * 86400.0), "30d": window(30 * 86400.0),
        "startups": len(counted),
        "shutdowns": sum(1 for s in counted if s.end is not None),
        "unexpected": sum(1 for s in counted if s.end_reason == UNEXPECTED),
        "start_failures": sum(1 for s in sessions if s.end_reason == START_FAILURE),
        "longest": max(durs) if durs else None,
        "average": (sum(durs) / len(durs)) if durs else None,
        "tracking_since": tracking_since,
        "covered": {k: now - v >= tracking_since for k, v in PERIOD_SECONDS.items()},
    }


def buckets(sessions: list[Session], period: str, now: float, tracking_since: float
            ) -> list[tuple[float, float]]:
    """[(начало интервала, часов работы)] — по часам для 24 ч, по дням для 7/30 дней.

    Интервалы, закончившиеся до начала учёта, не включаются (данных нет — это не ноль).
    """
    counted = [s for s in sessions if s.counted]
    dt_now = datetime.fromtimestamp(now)
    out: list[tuple[float, float]] = []
    if period == "24h":
        base = dt_now.replace(minute=0, second=0, microsecond=0)
        starts = [base - timedelta(hours=i) for i in range(23, -1, -1)]
        step = timedelta(hours=1)
    else:
        n = 7 if period == "7d" else 30
        base = dt_now.replace(hour=0, minute=0, second=0, microsecond=0)
        starts = [base - timedelta(days=i) for i in range(n - 1, -1, -1)]
        step = timedelta(days=1)
    for st in starts:
        b0, b1 = st.timestamp(), (st + step).timestamp()
        if b1 <= tracking_since:
            continue
        b1c = min(b1, now)
        hours = sum(_overlap(s.start, s.end if s.end is not None else now, b0, b1c)
                    for s in counted) / 3600.0
        out.append((b0, hours))
    return out


def segments(sessions: list[Session], period: str, now: float) -> list[tuple[float, float, Session]]:
    w0 = now - PERIOD_SECONDS[period]
    out = []
    for s in sessions:
        if not s.counted:
            continue
        e = s.end if s.end is not None else now
        if e > w0 and s.start < now:
            out.append((max(s.start, w0), min(e, now), s))
    out.sort(key=lambda t: t[0])
    return out
