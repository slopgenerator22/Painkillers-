import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from painkillers.core import uptime as U

T0 = 1_700_000_000.0


def mk(boot=None):
    d = Path(tempfile.mkdtemp())
    db = U.SessionDB(d / "s.sqlite3")
    return d, db, U.SessionTracker(db, boot, now=T0)


def P(pid, ct):
    return [(pid, ct)]


class Tracker(unittest.TestCase):
    def test_manual_start_stop(self):
        _, db, t = mk()
        t.observe(T0, [], False, None, False)                      # первое наблюдение: пусто
        t.observe(T0 + 10, P(1, T0 + 9), False, "general", True)
        t.observe(T0 + 100, P(1, T0 + 9), False, "general", False)
        s = db.sessions()
        self.assertEqual(len(s), 1)
        self.assertEqual(s[0].start, T0 + 9)                       # реальное время запуска процесса
        self.assertEqual(s[0].start_kind, U.S_MANUAL)
        t.observe(T0 + 160, [], False, None, True)                 # остановили сами
        s = db.sessions()[0]
        self.assertEqual((s.end, s.end_reason), (T0 + 160, U.MANUAL_STOP))
        self.assertEqual(len(db.sessions()), 1)

    def test_unexpected_termination(self):
        _, db, t = mk()
        t.observe(T0, [], False, None, False)
        t.observe(T0 + 5, P(7, T0 + 4), False, "g", True)
        t.observe(T0 + 60, [], False, None, False)                 # без команды
        s = db.sessions()[0]
        self.assertEqual(s.end_reason, U.UNEXPECTED)
        self.assertEqual(t.stats(T0 + 61)["unexpected"], 1)

    def test_windows_shutdown_reason(self):
        _, db, t = mk()
        t.observe(T0, P(1, T0 - 50), False, "g", False)             # уже работало
        self.assertEqual(db.sessions()[0].start_kind, U.S_DETECTED)
        t.mark_windows_shutdown()
        t.observe(T0 + 5, [], False, None, False)
        self.assertEqual(db.sessions()[0].end_reason, U.WIN_SHUTDOWN)

    def test_restart_changes_process_no_duplicates(self):
        _, db, t = mk()
        t.observe(T0, [], False, None, False)
        t.observe(T0 + 1, P(1, T0), False, "a", True)
        for i in range(5):                                          # повторные опросы — без дублей
            t.observe(T0 + 10 + i * 40, P(1, T0), False, "a", False)
        self.assertEqual(len(db.sessions()), 1)
        t.observe(T0 + 300, P(2, T0 + 299), False, "b", True)       # перезапуск
        ss = db.sessions()
        self.assertEqual(len(ss), 2)
        old = [s for s in ss if s.end is not None][0]
        self.assertEqual(old.end_reason, U.MANUAL_STOP)

    def test_recover_after_crash_continues_running_session(self):
        d, db, t = mk()
        t.observe(T0, [], False, None, False)
        t.observe(T0 + 1, P(1, T0), False, "g", True)
        t.observe(T0 + 100, P(1, T0), False, "g", False)
        db.close()
        # Painkillers убили; запрет продолжал работать
        db2 = U.SessionDB(d / "s.sqlite3")
        t2 = U.SessionTracker(db2)
        t2.observe(T0 + 500, P(1, T0), False, "g", False)
        ss = db2.sessions()
        self.assertEqual(len(ss), 1)                                # та же сессия, дубля нет
        self.assertIsNone(ss[0].end)
        self.assertEqual(ss[0].start, T0)

    def test_recover_after_reboot_closes_at_last_seen_unknown(self):
        d, db, t = mk()
        t.observe(T0, [], False, None, False)
        t.observe(T0 + 1, P(1, T0), False, "g", True)
        t.observe(T0 + 100, P(1, T0), False, "g", False)            # last_seen = T0+100
        db.close()
        db2 = U.SessionDB(d / "s.sqlite3")
        t2 = U.SessionTracker(db2, boot_time=T0 + 4000)
        t2.observe(T0 + 5000, [], False, None, False)               # после перезагрузки запрета нет
        s = db2.sessions()[0]
        self.assertEqual(s.end, T0 + 100)                           # конец = последнее подтверждённое
        self.assertEqual(s.end_reason, U.UNKNOWN)                   # причину не выдумываем

    def test_recover_with_shutdown_hint_and_service_autostart(self):
        d, db, t = mk()
        t.observe(T0, P(1, T0 - 5), False, "g", False)
        t.observe(T0 + 100, P(1, T0 - 5), False, "g", False)
        t.mark_windows_shutdown()
        db.close()
        boot = T0 + 3000
        db2 = U.SessionDB(d / "s.sqlite3")
        t2 = U.SessionTracker(db2, boot_time=boot)
        t2.observe(boot + 60, P(9, boot + 30), True, "svc-g", False)   # служба поднялась сама
        ss = db2.sessions()
        self.assertEqual(len(ss), 2)
        closed = [s for s in ss if s.end is not None][0]
        self.assertEqual(closed.end_reason, U.WIN_SHUTDOWN)
        cur = [s for s in ss if s.end is None][0]
        self.assertEqual(cur.start_kind, U.S_SERVICE)
        self.assertEqual(cur.mode, "service")

    def test_start_failure_not_counted_as_uptime(self):
        _, db, t = mk()
        t.record_start_failure("g", "нет прав", T0 + 5)
        st = t.stats(T0 + 100)
        self.assertEqual(st["start_failures"], 1)
        self.assertEqual(st["startups"], 0)
        self.assertEqual(st["24h"], 0)
        self.assertEqual(db.sessions()[0].end_reason, U.START_FAILURE)

    def test_pause_for_tests(self):
        _, db, t = mk()
        t.observe(T0, [], False, None, False)
        t.observe(T0 + 1, P(1, T0), False, "g", True)
        t.pause(T0 + 50)
        self.assertEqual(db.sessions()[0].end_reason, U.MANUAL_STOP)
        self.assertIsNone(t.current)

    def test_stats_and_buckets(self):
        _, db, t = mk()
        now = datetime(2024, 3, 10, 12, 30).timestamp()
        h = 3600.0
        t.db.set_meta("tracking_since", repr(now - 40 * 86400))
        for start, end, reason in [(now - 30 * h, now - 28 * h, U.MANUAL_STOP),
                                   (now - 10 * h, now - 9 * h, U.UNEXPECTED)]:
            sid = db.add(U.Session(0, start, None, "g", "process", U.S_MANUAL, None, start, "p1@1"))
            db.close_session(sid, end, reason)
        db.add(U.Session(0, now - 3 * h, None, "g", "process", U.S_MANUAL, None, now, "p2@2"))
        st = t.stats(now)
        self.assertAlmostEqual(st["current"], 3 * h)
        self.assertAlmostEqual(st["24h"], (1 + 3) * h)              # 1 ч + текущие 3 ч; первая сессия вне окна 24ч
        self.assertAlmostEqual(st["7d"], (2 + 1 + 3) * h)
        self.assertEqual(st["startups"], 3)
        self.assertEqual(st["shutdowns"], 2)
        self.assertEqual(st["unexpected"], 1)
        self.assertAlmostEqual(st["longest"], 3 * h)
        self.assertAlmostEqual(st["average"], 2 * h)
        b = U.buckets(db.sessions(), "24h", now, now - 40 * 86400)
        self.assertEqual(len(b), 24)
        self.assertAlmostEqual(sum(v for _, v in b), 4.0, places=2)
        # до начала учёта данных нет — корзины не создаются (а не нули)
        b2 = U.buckets(db.sessions(), "7d", now, now - 2 * 86400)
        self.assertLessEqual(len(b2), 3)
        seg = U.segments(db.sessions(), "24h", now)
        self.assertEqual(len(seg), 2)
        self.assertGreaterEqual(seg[0][0], now - 86400)

    def test_corrupt_db_recovered(self):
        d = Path(tempfile.mkdtemp())
        (d / "s.sqlite3").write_bytes(b"not a database" * 100)
        db = U.SessionDB(d / "s.sqlite3")
        self.assertIsNotNone(db.recovered_from)
        self.assertEqual(db.sessions(), [])


if __name__ == "__main__":
    unittest.main()
