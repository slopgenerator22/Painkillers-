"""Мониторинг качества связи по результатам проб (без Qt).

Одиночный скачок задержки или единичная ошибка событий не создают: нужны несколько
подряд неудачных проверок. Пороги задаются профилем чувствительности.
"""
from __future__ import annotations

from dataclasses import dataclass

# профиль: (подряд неудач у одной цели, подряд плохих пакетов, подряд хороших для восстановления)
PROFILES = {
    "low": dict(fail_streak=5, degrade_batches=5, recover_batches=3, latency_ms=1200.0,
                repeat_count=10),
    "normal": dict(fail_streak=3, degrade_batches=3, recover_batches=2, latency_ms=800.0,
                   repeat_count=6),
    "high": dict(fail_streak=2, degrade_batches=2, recover_batches=2, latency_ms=500.0,
                 repeat_count=4),
}
SENSITIVITY_TITLES = {"low": "низкая", "normal": "средняя", "high": "высокая"}
FAIL_RATIO = 0.5
REPEAT_WINDOW = 600.0      # сек.


@dataclass(frozen=True)
class HealthEvent:
    kind: str     # degraded | service_down | restored | repeated
    key: str
    detail: str = ""


class HealthMonitor:
    def __init__(self, sensitivity: str = "normal"):
        self.set_sensitivity(sensitivity)
        self.reset()

    def set_sensitivity(self, name: str) -> None:
        self.profile = PROFILES.get(name, PROFILES["normal"])

    def reset(self) -> None:
        self._streak: dict[str, int] = {}
        self._down: set[str] = set()
        self._bad_batches = 0
        self._good_batches = 0
        self.degraded = False
        self._fail_times: list[float] = []
        self._last_repeat = -1e18

    @property
    def problem(self) -> bool:
        return self.degraded or bool(self._down)

    def feed(self, batch: list[tuple[str, float | None]], now: float) -> list[HealthEvent]:
        """batch — [(имя цели, мс или None)]. Возвращает новые события."""
        events: list[HealthEvent] = []
        if not batch:
            return events
        p = self.profile
        was_problem = self.problem

        fails = 0
        lat: list[float] = []
        for name, ms in batch:
            if ms is None:
                fails += 1
                self._fail_times.append(now)
                n = self._streak[name] = self._streak.get(name, 0) + 1
                if n >= p["fail_streak"] and name not in self._down:
                    self._down.add(name)
                    events.append(HealthEvent("service_down", name, f"{name}: {n} проверок подряд без ответа"))
            else:
                lat.append(ms)
                self._streak[name] = 0
                self._down.discard(name)

        avg = sum(lat) / len(lat) if lat else None
        bad = fails / len(batch) >= FAIL_RATIO or (avg is not None and avg > p["latency_ms"])
        if bad:
            self._bad_batches += 1
            self._good_batches = 0
            if self._bad_batches >= p["degrade_batches"] and not self.degraded:
                self.degraded = True
                why = ("ошибки в %d из %d проверок" % (fails, len(batch)) if fails / len(batch) >= FAIL_RATIO
                       else f"средняя задержка {avg:.0f} мс")
                events.append(HealthEvent("degraded", "conn", why))
        else:
            self._good_batches += 1
            self._bad_batches = 0
            if self.degraded and self._good_batches >= p["recover_batches"]:
                self.degraded = False

        self._fail_times = [t for t in self._fail_times if now - t <= REPEAT_WINDOW]
        if (len(self._fail_times) >= p["repeat_count"] and now - self._last_repeat > REPEAT_WINDOW
                and not any(e.kind == "degraded" for e in events)):
            self._last_repeat = now
            events.append(HealthEvent("repeated", "repeat",
                                      f"{len(self._fail_times)} ошибок за {int(REPEAT_WINDOW // 60)} мин"))

        if was_problem and not self.problem:
            events.append(HealthEvent("restored", "conn", ""))
        return events
