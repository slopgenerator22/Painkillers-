"""Ритм «пульса» главной кнопки и цвет состояния по среднему пингу (без Qt, тестируется отдельно)."""
from __future__ import annotations

PERIOD_MIN = 0.6     # секунд на удар при очень хорошем пинге
PERIOD_MAX = 2.4     # секунд на удар при пинге от PING_CAP и выше
PERIOD_IDLE = 1.6    # пинг ещё не измерен
PING_CAP = 300.0     # мс: дальше замедляться некуда
PING_GOOD = 120.0    # мс: до этого значения — лаймовый цвет
PING_OK = 250.0      # мс: до этого значения — янтарный, дальше коралловый


def pulse_period(ping: float | None) -> float:
    """Чем выше пинг, тем медленнее пульс: 40 мс ≈ 0.8 с, 150 мс = 1.5 с, 300 мс и выше = 2.4 с."""
    if ping is None or ping < 0:
        return PERIOD_IDLE
    frac = min(float(ping), PING_CAP) / PING_CAP
    return PERIOD_MIN + frac * (PERIOD_MAX - PERIOD_MIN)


def ping_tone(ping: float | None) -> str:
    """lime — хорошо, amber — терпимо, coral — плохо. Неизвестный пинг считаем нейтральным (lime)."""
    if ping is None or ping < 0:
        return "lime"
    if ping < PING_GOOD:
        return "lime"
    if ping < PING_OK:
        return "amber"
    return "coral"
