"""Тесты истории тестов, записи прогона и аналитики (без Qt)."""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from painkillers.core import analytics as A  # noqa: E402
from painkillers.core import history as H  # noqa: E402
from painkillers.core.runrecorder import RunRecorder  # noqa: E402


def rec(name, ts, ok, bad, kind=H.STANDARD, latency=None, status=None, **kw):
    return H.TestRecord(strategy=name, ts=ts, kind=kind, ok=ok, bad=bad, latency=latency,
                        status=status or H.classify(ok, bad), **kw)


class DbTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "h.sqlite3"
        self.db = H.HistoryDB(self.path, limit=50)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_persistence_across_reopen(self):
        self.db.add(rec("a", 100, 8, 2, latency=40.0, raw="строка"))
        self.db.add(rec("b", 200, 5, 5))
        self.db.close()
        db2 = H.HistoryDB(self.path)
        got = db2.query(order_by="ts", descending=False)
        self.assertEqual([r.strategy for r in got], ["a", "b"])
        self.assertAlmostEqual(got[0].success_pct, 80.0)
        full, raw = db2.get(got[0].id)
        self.assertEqual(raw, "строка")
        db2.close()

    def test_filters_and_sorting(self):
        self.db.add(rec("a", 100, 10, 0))
        self.db.add(rec("a", 200, 5, 5, kind=H.DPI))
        self.db.add(rec("b", 300, 1, 9))
        self.assertEqual(len(self.db.query(strategies=["a"])), 2)
        self.assertEqual(len(self.db.query(kind=H.DPI)), 1)
        self.assertEqual(len(self.db.query(since=150)), 2)
        self.assertEqual(len(self.db.query(until=150)), 1)
        best_first = self.db.query(order_by="success_pct", descending=True)
        self.assertEqual(best_first[0].strategy, "a")

    def test_null_values_sorted_last_not_zero(self):
        self.db.add(rec("nodata", 100, 0, 0, status=H.NO_START))
        self.db.add(rec("real", 200, 1, 9))  # 10 %
        asc = self.db.query(order_by="success_pct", descending=False)
        self.assertEqual(asc[0].strategy, "real")
        self.assertIsNone(asc[-1].success_pct)

    def test_delete_and_clear(self):
        i1 = self.db.add(rec("a", 1, 1, 0))
        self.db.add(rec("b", 2, 1, 0))
        self.assertEqual(self.db.delete([i1]), 1)
        self.assertEqual(self.db.count(), 1)
        self.assertEqual(self.db.clear(), 1)
        self.assertEqual(self.db.count(), 0)

    def test_limit_prunes_oldest(self):
        self.db.set_limit(10)
        for i in range(25):
            self.db.add(rec("a", float(i), 1, 0))
        self.assertEqual(self.db.count(), 10)
        self.assertEqual(min(r.ts for r in self.db.query()), 15.0)

    def test_corrupt_file_is_replaced_and_backed_up(self):
        self.db.close()
        self.path.write_bytes(b"this is not a sqlite database" * 100)
        db = H.HistoryDB(self.path)
        self.assertIsNotNone(db.recovered_from)
        self.assertTrue(db.recovered_from.exists())
        db.add(rec("a", 1, 1, 0))
        self.assertEqual(db.count(), 1)
        db.close()

    def test_migration_from_config_is_idempotent_and_keeps_source(self):
        results = {"general (ALT)": {"ts": 1000.0, "ok": 9, "bad": 1, "ping": 33.5,
                                     "kind": "standard", "started": True},
                   "general (EXP)": {"ts": 1001.0, "ok": 0, "bad": 0, "ping": None,
                                     "kind": "standard", "started": False}}
        snapshot = dict(results)
        self.assertEqual(self.db.migrate_from_config(results), 2)
        self.assertEqual(self.db.migrate_from_config(results), 0)
        self.assertEqual(results, snapshot)
        rows = {r.strategy: r for r in self.db.query()}
        self.assertEqual(rows["general (EXP)"].status, H.NO_START)
        self.assertIsNone(rows["general (EXP)"].success_pct)
        self.assertEqual(rows["general (ALT)"].source, "migrated")
        self.assertAlmostEqual(rows["general (ALT)"].latency, 33.5)


STD_OUTPUT = """\
[1/3] general.bat
  DiscordMain  HTTP:OK TLS1.2:OK TLS1.3:OK   Ping: 40 ms
  YouTubeWeb   HTTP:OK TLS1.2:ERROR TLS1.3:UNSUP   Ping: 60 ms
[2/3] general (ALT).bat
Strategy failed to start
[3/3] general (ALT2).bat
  DiscordMain  HTTP:ERROR TLS1.2:ERROR TLS1.3:ERROR   Ping: Timeout
=== ANALYTICS ===
general : HTTP OK: 4, ERR: 1, UNSUP: 1, Ping OK: 2, Fail: 0
general (ALT2) : HTTP OK: 0, ERR: 3, UNSUP: 0, Ping OK: 0, Fail: 1
Best strategy: general
Results saved to C:\\x\\report.txt
"""


class RecorderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = H.HistoryDB(Path(self.tmp.name) / "h.sqlite3")
        self.t = [1000.0]

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def now(self):
        self.t[0] += 10.0
        return self.t[0]

    def test_full_run_is_recorded_with_raw_output(self):
        r = RunRecorder(self.db, H.STANDARD, now=self.now)
        for line in STD_OUTPUT.splitlines():
            r.on_line(line)
        out = r.finish(cancelled=False)
        by = {x.strategy: x for x in out}
        self.assertEqual(set(by), {"general", "general (ALT)", "general (ALT2)"})
        g = by["general"]
        self.assertEqual((g.ok, g.bad, g.unsup), (6, 1, 1))     # HTTP OK + Ping OK; ERR + Fail
        self.assertAlmostEqual(g.success_pct, 600 / 7, places=3)
        self.assertAlmostEqual(g.latency, 50.0)
        self.assertEqual(g.status, H.PARTIAL)
        self.assertGreater(g.duration, 0)
        _, raw = self.db.get(g.id)
        self.assertIn("DiscordMain", raw)
        self.assertIn("итог тестера", raw)
        self.assertNotIn("general (ALT).bat", raw)             # чужой блок не попал
        self.assertEqual(by["general (ALT)"].status, H.NO_START)
        self.assertIsNone(by["general (ALT)"].success_pct)
        self.assertEqual(by["general (ALT2)"].status, H.FAILED)
        self.assertEqual(r.best, "general")
        self.assertEqual(g.extra.get("report"), None)           # путь отчёта пишется в БД
        stored = {x.strategy: x for x in self.db.query()}
        self.assertEqual(stored["general"].extra.get("report"), "C:\\x\\report.txt")

    def test_interrupted_run_keeps_partial_data(self):
        r = RunRecorder(self.db, H.STANDARD, now=self.now)
        for line in STD_OUTPUT.splitlines()[:3]:   # только первая стратегия, без итогов
            r.on_line(line)
        out = r.finish(cancelled=True)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].status, H.INTERRUPTED)
        self.assertEqual(out[0].ok, 3 + 1)

    def test_dpi_analytics(self):
        r = RunRecorder(self.db, H.DPI, now=self.now)
        for line in ["[1/1] general.bat", "general : OK: 6, FAIL: 1, UNSUP: 2, BLOCKED: 3"]:
            r.on_line(line)
        (x,) = r.finish(cancelled=False)
        self.assertEqual((x.kind, x.ok, x.bad, x.unsup), (H.DPI, 6, 4, 2))
        self.assertEqual(x.extra["blocked"], 3)


class AnalyticsTests(unittest.TestCase):
    def test_ranking_accounts_for_sample_size(self):
        recs = [rec("lucky", 1, 10, 0)]                                  # 1 тест, 100 %
        recs += [rec("stable", 10 + i, 95, 5) for i in range(10)]          # 10 тестов, 95 %
        recs += [rec("weak", 30 + i, 50, 50) for i in range(5)]
        rows = A.ranking(recs)
        self.assertEqual([r.name for r in rows][:2], ["stable", "lucky"])
        lucky = next(r for r in rows if r.name == "lucky")
        self.assertTrue(lucky.low_sample)
        self.assertFalse(next(r for r in rows if r.name == "stable").low_sample)

    def test_missing_data_is_not_zero(self):
        recs = [rec("a", 1, 0, 0, status=H.NO_START), rec("a", 2, 8, 2, latency=None)]
        s = A.series_by_strategy(recs, "success")
        self.assertEqual(s["a"], [(2, 80.0)])
        self.assertEqual(A.series_by_strategy(recs, "latency"), {})
        self.assertEqual(A.series_by_strategy(recs, "errors")["a"], [(2, 2.0)])
        row = A.ranking(recs)[0]
        self.assertAlmostEqual(row.avg_success, 80.0)
        self.assertEqual(row.avg_errors, 2.0)

    def test_all_no_start_goes_last(self):
        recs = [rec("dead", 1, 0, 0, status=H.NO_START), rec("ok", 2, 1, 9)]
        self.assertEqual(A.ranking(recs)[-1].name, "dead")

    def test_summary_and_period(self):
        now = 10 * 86400.0
        recs = [rec("a", now - 100, 10, 0), rec("a", now - 3 * 86400, 5, 5),
                rec("b", now - 9 * 86400, 10, 0)]
        s = A.summarize(recs)
        self.assertEqual((s.total, s.strategies, s.successful_runs), (3, 2, 2))
        self.assertEqual(s.most_tested, ("a", 2))
        self.assertEqual(len(A.within(recs, "24h", now)), 1)
        self.assertEqual(len(A.within(recs, "7d", now)), 2)
        self.assertEqual(len(A.within(recs, "all", now)), 3)

    def test_empty(self):
        s = A.summarize([])
        self.assertEqual((s.total, s.most_tested, s.best), (0, None, None))
        self.assertEqual(A.ranking([]), [])


if __name__ == "__main__":
    unittest.main()
