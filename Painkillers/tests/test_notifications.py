import unittest

from painkillers.core import notifications as N
from painkillers.core.health import HealthMonitor


class FakeBackend:
    available = True

    def __init__(self, ok=True):
        self.ok, self.calls = ok, []

    def send(self, title, body):
        self.calls.append((title, body))
        return self.ok


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def make(settings=None, backend=None):
    clock = Clock()
    s = N.load_settings(settings)
    warns = []
    n = N.Notifier(lambda: s, backend or FakeBackend(), now=clock, threaded=False,
                   on_unsupported=warns.append)
    return n, clock, s, warns


class NotifierTests(unittest.TestCase):
    def test_sent_and_deduped(self):
        n, clock, _, _ = make()
        self.assertTrue(n.notify(N.ZAPRET, "start", "t", "b"))
        self.assertFalse(n.notify(N.ZAPRET, "start", "t", "b"))      # дубликат
        clock.t += 301
        self.assertTrue(n.notify(N.ZAPRET, "start", "t", "b"))       # cooldown прошёл
        self.assertEqual(len(n.backend.calls), 2)

    def test_toggles(self):
        n, _, s, _ = make({"testing": False})
        self.assertFalse(n.notify(N.TESTING, "k", "t"))
        self.assertTrue(n.notify(N.ERRORS, "k2", "t"))
        s["enabled"] = False
        self.assertFalse(n.notify(N.ERRORS, "k3", "t"))

    def test_settings_validation(self):
        s = N.load_settings({"enabled": "yes", "zapret": False, "bogus": 1, "sensitivity": "high"})
        self.assertTrue(s["enabled"])           # неверный тип отброшен
        self.assertFalse(s["zapret"])
        self.assertNotIn("bogus", s)
        self.assertEqual(s["sensitivity"], "high")

    def test_unsupported_environment(self):
        n, _, _, warns = make(backend=N.NullBackend())
        self.assertFalse(n.notify(N.ZAPRET, "a", "t"))
        self.assertFalse(n.notify(N.ZAPRET, "b", "t"))
        self.assertEqual(len(warns), 1)         # предупреждение один раз

    def test_backend_failures_disable(self):
        n, _, _, warns = make(backend=FakeBackend(ok=False))
        for i in range(5):
            n.notify(N.ZAPRET, f"k{i}", "t")
        self.assertTrue(n.unsupported)
        self.assertEqual(len(warns), 1)

    def test_threaded_worker_exits(self):
        be = FakeBackend()
        n = N.Notifier(lambda: N.load_settings(None), be)
        self.assertTrue(n.notify(N.ZAPRET, "x", "t", "b"))
        n._thread.join(10)
        self.assertEqual(len(be.calls), 1)


def batch(*ms):
    return [(f"t{i}", v) for i, v in enumerate(ms)]


class HealthTests(unittest.TestCase):
    def test_single_spike_ignored(self):
        h = HealthMonitor("normal")
        ev = h.feed(batch(50, 3000, 60, 55), 1)
        ev += h.feed(batch(50, 52, 60, 55), 5)
        self.assertEqual(ev, [])

    def test_sustained_degradation_then_restored(self):
        h = HealthMonitor("normal")
        kinds = []
        for i in range(3):
            kinds += [e.kind for e in h.feed(batch(None, None, 50, None), i * 4)]
        self.assertIn("degraded", kinds)
        self.assertEqual(kinds.count("degraded"), 1)      # не повторяется
        k2 = []
        for i in range(3, 6):
            k2 += [e.kind for e in h.feed(batch(50, 55, 60, 52), i * 4)]
        self.assertEqual(k2.count("restored"), 1)
        self.assertFalse(h.problem)

    def test_service_down_needs_consecutive_failures(self):
        h = HealthMonitor("normal")
        down = []
        for i, v in enumerate([None, None, 50, None, None, None]):
            down += [e for e in h.feed([("yt", v), ("ok", 40)], i * 4) if e.kind == "service_down"]
        self.assertEqual(len(down), 1)
        self.assertEqual(down[0].key, "yt")

    def test_high_latency_is_degradation(self):
        h = HealthMonitor("normal")
        ev = []
        for i in range(3):
            ev += h.feed(batch(2000, 1900, 2100, 1800), i * 4)
        self.assertEqual([e.kind for e in ev], ["degraded"])

    def test_repeated_problems(self):
        h = HealthMonitor("high")
        ev = []
        for i in range(6):          # по одной ошибке в пакете: не деградация, но повторяется
            ev += h.feed(batch(None, 50, 50, 50) if i % 2 == 0 else batch(50, 50, None, 50), i * 4)
        self.assertIn("repeated", [e.kind for e in ev])


if __name__ == "__main__":
    unittest.main()


class VersionTests(unittest.TestCase):
    def test_is_newer(self):
        from painkillers.core.updates import is_newer
        self.assertTrue(is_newer("v1.2.0", "1.1.9"))
        self.assertTrue(is_newer("1.10.0", "1.9.0"))
        self.assertFalse(is_newer("1.0.0", "1.0.0"))
        self.assertFalse(is_newer("", "1.0.0"))
