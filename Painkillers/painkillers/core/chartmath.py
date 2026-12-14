"""Геометрия и форматирование графиков без Qt (чтобы это можно было проверить тестами)."""
from __future__ import annotations

import math
from datetime import datetime


def nice_ticks(lo: float, hi: float, target: int = 5) -> list[float]:
    """«Круглые» значения делений оси между lo и hi (включительно по границам шага)."""
    if not (math.isfinite(lo) and math.isfinite(hi)):
        return []
    if hi < lo:
        lo, hi = hi, lo
    if hi == lo:
        return [lo]
    raw = (hi - lo) / max(1, target)
    mag = 10 ** math.floor(math.log10(raw))
    step = mag
    for m in (1, 2, 2.5, 5, 10):
        step = m * mag
        if raw <= step:
            break
    start = math.floor(lo / step) * step
    out, v = [], start
    while v <= hi + step * 1e-9:
        if v >= lo - step * 1e-9:
            out.append(round(v, 10))
        v += step
    return out


def value_range(values: list[float], *, floor_zero: bool, fixed: tuple[float, float] | None = None
                ) -> tuple[float, float]:
    """Диапазон оси Y: фиксированный, либо по данным с небольшим запасом."""
    if fixed is not None:
        return fixed
    if not values:
        return (0.0, 1.0)
    lo, hi = min(values), max(values)
    if floor_zero:
        lo = min(0.0, lo)
    if hi == lo:
        hi = lo + 1.0
    pad = (hi - lo) * 0.08
    return (lo if floor_zero else lo - pad, hi + pad)


def nearest_point(points: list[tuple[float, float, object]], x: float, y: float,
                  max_dist: float = 22.0):
    """Ближайшая к курсору точка среди (px, py, payload) в радиусе max_dist; иначе None."""
    best, best_d = None, max_dist * max_dist
    for px, py, payload in points:
        d = (px - x) ** 2 + (py - y) ** 2
        if d <= best_d:
            best, best_d = (px, py, payload), d
    return best


def fmt_time(ts: float, span_seconds: float) -> str:
    dt = datetime.fromtimestamp(ts)
    if span_seconds <= 36 * 3600:
        return dt.strftime("%H:%M")
    return dt.strftime("%d.%m")


def fmt_full_time(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%d.%m.%Y %H:%M:%S")


def fmt_value(v: float, unit: str = "") -> str:
    if abs(v - round(v)) < 1e-9:
        s = str(int(round(v)))
    else:
        s = f"{v:.1f}"
    return f"{s} {unit}".strip() if unit == "мс" else f"{s}{unit}"


def fmt_duration(sec: float | None) -> str:
    if sec is None:
        return "—"
    sec = int(max(0, sec))
    d, rem = divmod(sec, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    if d:
        return f"{d} д {h} ч {m} мин"
    if h:
        return f"{h} ч {m} мин"
    if m:
        return f"{m} мин {s} с"
    return f"{s} с"
