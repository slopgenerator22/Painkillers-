"""Тесты ритма пульса кнопки (без Qt). Запуск: python -m unittest discover -s tests -v"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from painkillers.core.pulse import (PERIOD_IDLE, PERIOD_MAX, PERIOD_MIN, ping_tone,  # noqa: E402
                                    pulse_period)


class PulseTests(unittest.TestCase):
    def test_period_grows_with_ping(self):
        self.assertAlmostEqual(pulse_period(0), PERIOD_MIN)
        self.assertLess(pulse_period(40), pulse_period(150))
        self.assertLess(pulse_period(150), pulse_period(299))

    def test_period_is_capped(self):
        self.assertAlmostEqual(pulse_period(300), PERIOD_MAX)
        self.assertAlmostEqual(pulse_period(5000), PERIOD_MAX)

    def test_unknown_ping_uses_idle_period(self):
        self.assertEqual(pulse_period(None), PERIOD_IDLE)
        self.assertEqual(pulse_period(-1), PERIOD_IDLE)

    def test_tone_thresholds(self):
        self.assertEqual(ping_tone(None), "lime")
        self.assertEqual(ping_tone(42), "lime")
        self.assertEqual(ping_tone(119.9), "lime")
        self.assertEqual(ping_tone(120), "amber")
        self.assertEqual(ping_tone(249), "amber")
        self.assertEqual(ping_tone(250), "coral")
        self.assertEqual(ping_tone(900), "coral")


if __name__ == "__main__":
    unittest.main()
