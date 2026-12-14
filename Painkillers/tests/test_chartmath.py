import unittest

from painkillers.core import chartmath as cm


class ChartMath(unittest.TestCase):
    def test_ticks(self):
        t = cm.nice_ticks(0, 100, 4)
        self.assertEqual(t[0], 0)
        self.assertEqual(t[-1], 100)
        self.assertTrue(all(b > a for a, b in zip(t, t[1:])))
        self.assertEqual(cm.nice_ticks(5, 5), [5])
        self.assertEqual(cm.nice_ticks(float("nan"), 3), [])

    def test_range(self):
        self.assertEqual(cm.value_range([1, 2], floor_zero=True, fixed=(0, 100)), (0, 100))
        lo, hi = cm.value_range([5, 5], floor_zero=False)
        self.assertLess(lo, hi)
        self.assertEqual(cm.value_range([], floor_zero=True), (0.0, 1.0))
        lo, _ = cm.value_range([3, 9], floor_zero=True)
        self.assertEqual(lo, 0.0)

    def test_nearest(self):
        pts = [(10, 10, "a"), (100, 100, "b")]
        self.assertEqual(cm.nearest_point(pts, 12, 11)[2], "a")
        self.assertIsNone(cm.nearest_point(pts, 50, 50, 10))

    def test_format(self):
        self.assertEqual(cm.fmt_value(80.0, "%"), "80%")
        self.assertEqual(cm.fmt_value(12.34, "мс"), "12.3 мс")
        self.assertEqual(cm.fmt_duration(None), "—")
        self.assertEqual(cm.fmt_duration(3700), "1 ч 1 мин")
        self.assertEqual(cm.fmt_duration(5), "5 с")


if __name__ == "__main__":
    unittest.main()
