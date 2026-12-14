"""Аналитика по истории тестов (без Qt): ряды для графиков, сводка и рейтинг.

Принципы: только реальные записи; отсутствующее значение (None) никогда не заменяется нулём;
стандартные и DPI-тесты не смешиваются (вызывающий код фильтрует по kind); рейтинг учитывает
размер выборки, поэтому одна удачная проверка не обгоняет стабильную стратегию.
"""
from __future__ import annotations

from dataclasses import dataclass

from .history import OK, TestRecord

PERIODS: dict[str, float | None] = {"24h": 86400.0, "7d": 7 * 86400.0, "30d": 30 * 86400.0,
                                    "all": None}
PERIOD_TITLES = {"24h": "24 часа", "7d": "7 дней", "30d": "30 дней", "all": "всё время"}

# метрика -> (подпись, единица, «чем больше, тем лучше»)
METRICS = {
    "success": ("Успех", "%", True),
    "errors": ("Ошибки", "", False),
    "latency": ("Задержка", "мс", False),
    "ok_checks": ("Успешные проверки", "", True),
}

# Порог: меньше стольких тестов — оценка считается ненадёжной.
MIN_RELIABLE = 3
# Вес «априорного» среднего в рейтинге, в числе тестов.
PRIOR_WEIGHT = 3.0


def period_start(period: str, now: float) -> float | None:
    span = PERIODS.get(period)
    return None if span is None else now - span


def within(records: list[TestRecord], period: str, now: float) -> list[TestRecord]:
    start = period_start(period, now)
    return [r for r in records if start is None or r.ts >= start]


def metric_value(rec: TestRecord, metric: str) -> float | None:
    """Значение метрики записи; None — данных нет (не ноль)."""
    if metric == "success":
        return rec.success_pct
    if metric == "errors":
        return float(rec.bad) if rec.status not in ("no_start",) else None
    if metric == "latency":
        return rec.latency
    if metric == "ok_checks":
        return float(rec.ok) if rec.status not in ("no_start",) else None
    return None


def series_by_strategy(records: list[TestRecord], metric: str,
                       strategies: list[str] | None = None) -> dict[str, list[tuple[float, float]]]:
    """{стратегия: [(время, значение)]} по возрастанию времени; пустые значения пропускаются."""
    out: dict[str, list[tuple[float, float]]] = {}
    for r in sorted(records, key=lambda x: x.ts):
        if strategies is not None and r.strategy not in strategies:
            continue
        v = metric_value(r, metric)
        if v is None:
            continue
        out.setdefault(r.strategy, []).append((r.ts, v))
    return out


@dataclass
class Summary:
    total: int
    strategies: int
    successful_runs: int
    most_tested: tuple[str, int] | None
    best: tuple[str, float, int] | None   # (стратегия, оценка с поправкой на выборку, число тестов)


def summarize(records: list[TestRecord]) -> Summary:
    counts: dict[str, int] = {}
    for r in records:
        counts[r.strategy] = counts.get(r.strategy, 0) + 1
    most = max(counts.items(), key=lambda kv: (kv[1], kv[0])) if counts else None
    rows = ranking(records)
    best = (rows[0].name, rows[0].score, rows[0].tests) if rows else None
    return Summary(total=len(records), strategies=len(counts),
                   successful_runs=sum(1 for r in records if r.status == OK),
                   most_tested=most, best=best)


@dataclass
class RankRow:
    name: str
    tests: int
    avg_success: float | None
    avg_errors: float | None
    latest_pct: float | None
    latest_status: str
    last_ts: float
    score: float
    low_sample: bool


def ranking(records: list[TestRecord], prior_weight: float = PRIOR_WEIGHT) -> list[RankRow]:
    """Рейтинг по среднему успеху с поправкой на размер выборки.

    score = (n·среднее + k·общее_среднее) / (n + k): стратегия с одним идеальным тестом
    остаётся близко к общему среднему и не обгоняет стабильно проверяемую.
    Стратегии без единого процента успеха (все прогоны не запустились) идут в конец.
    """
    by: dict[str, list[TestRecord]] = {}
    for r in records:
        by.setdefault(r.strategy, []).append(r)
    pcts = [r.success_pct for r in records if r.success_pct is not None]
    global_mean = sum(pcts) / len(pcts) if pcts else 0.0
    rows: list[RankRow] = []
    for name, recs in by.items():
        recs.sort(key=lambda x: x.ts)
        vals = [r.success_pct for r in recs if r.success_pct is not None]
        errs = [float(r.bad) for r in recs if r.status != "no_start"]
        latest = recs[-1]
        n = len(vals)
        if n:
            mean = sum(vals) / n
            score = (n * mean + prior_weight * global_mean) / (n + prior_weight)
        else:
            mean, score = None, -1.0
        rows.append(RankRow(
            name=name, tests=len(recs), avg_success=mean,
            avg_errors=(sum(errs) / len(errs)) if errs else None,
            latest_pct=latest.success_pct, latest_status=latest.status, last_ts=latest.ts,
            score=score, low_sample=n < MIN_RELIABLE))
    rows.sort(key=lambda r: (-r.score, -r.tests, -r.last_ts, r.name.lower()))
    return rows
