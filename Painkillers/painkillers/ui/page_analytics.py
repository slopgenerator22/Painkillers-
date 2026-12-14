"""Аналитика по истории тестов: графики и рейтинг стратегий."""
from __future__ import annotations

import time
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ..core import analytics, history
from . import theme
from .bg import run_bg
from .charts import ChartWidget
from .context import AppContext
from .widgets import Card, MenuButton, PickDialog, PillButton, make_label

_PERIODS = [("30d", "30 дней"), ("24h", "24 часа"), ("7d", "7 дней"), ("all", "всё время")]
_METRICS = [("success", "Успех, %"), ("errors", "Ошибки"), ("latency", "Задержка, мс"),
            ("ok_checks", "Успешные проверки")]
_CHART_TYPES = [("line", "линия"), ("points", "точки"), ("bars", "столбцы")]
_UNITS = {"success": "%", "errors": "", "latency": "мс", "ok_checks": ""}
AUTO_TOP = 3


class AnalyticsPane(QWidget):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.kind = history.STANDARD
        self.chosen: list[str] | None = None     # None — автоматически лучшие по рейтингу
        self._gen = 0
        self._records: list[history.TestRecord] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.b_std = PillButton("Стандартные", "filter", 34)
        self.b_dpi = PillButton("DPI", "filter", 34)
        for b, k in ((self.b_std, history.STANDARD), (self.b_dpi, history.DPI)):
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, kk=k: self._set_kind(kk))
            bar.addWidget(b)
        self.b_std.setChecked(True)
        self.f_metric = MenuButton("Метрика", _METRICS)
        self.f_type = MenuButton("График", _CHART_TYPES)
        self.f_period = MenuButton("Период", _PERIODS)
        self.b_pick = PillButton("Стратегии: авто", "outline", 34)
        self.b_pick.clicked.connect(self._pick)
        for w in (self.f_metric, self.f_type, self.f_period):
            w.changed.connect(lambda _k: self._render())
            bar.addWidget(w)
        self.f_period.changed.connect(lambda _k: self.reload())
        bar.addStretch(1)
        bar.addWidget(self.b_pick)
        root.addLayout(bar)

        card = Card()
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 12, 14, 12)
        self.chart = ChartWidget()
        cl.addWidget(self.chart)
        root.addWidget(card, 3)

        self.note = make_label("", "small", wrap=True)
        root.addWidget(self.note)

        self.rank = QTableWidget(0, 7)
        self.rank.setHorizontalHeaderLabels(["#", "Стратегия", "Тестов", "Средний успех",
                                             "Ср. ошибки", "Последний", "Дата"])
        self.rank.verticalHeader().setVisible(False)
        self.rank.setShowGrid(False)
        self.rank.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.rank.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.rank.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        hh = self.rank.horizontalHeader()
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for i in (0, 2, 3, 4, 5, 6):
            hh.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.rank, 2)

        ctx.history_changed.connect(self._on_history_changed)
        self._dirty = True

    # --- события --------------------------------------------------------
    def _on_history_changed(self) -> None:
        if self.isVisible():
            self.reload()
        else:
            self._dirty = True   # обновимся при показе

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        if self._dirty:
            self.reload()

    def _set_kind(self, kind: str) -> None:
        self.kind = kind
        self.chosen = None
        self.b_std.setChecked(kind == history.STANDARD)
        self.b_dpi.setChecked(kind == history.DPI)
        self.reload()

    # --- загрузка -------------------------------------------------------
    def reload(self) -> None:
        self._dirty = False
        self._gen += 1
        gen = self._gen
        db, kind = self.ctx.history, self.kind
        span = analytics.PERIODS.get(self.f_period.key())
        since = None if span is None else time.time() - span
        self.chart.set_loading(True)
        run_bg(self, lambda: db.query(kind=kind, since=since, order_by="ts", descending=False),
               lambda res, err, g=gen: self._loaded(g, res, err))

    def _loaded(self, gen: int, res, err) -> None:
        if gen != self._gen:
            return
        self.chart.set_loading(False)
        if err is not None or res is None:
            self.chart.set_data({}, kind="line", empty_text=f"Ошибка чтения истории: {err}")
            return
        self._records = res
        self._render()

    # --- выбор стратегий ------------------------------------------------
    def _all_names(self) -> list[str]:
        return sorted({r.strategy for r in self._records}, key=str.lower)

    def _effective(self) -> list[str]:
        if self.chosen is not None:
            return [n for n in self.chosen if n in set(self._all_names())]
        return [r.name for r in analytics.ranking(self._records)[:AUTO_TOP]]

    def _pick(self) -> None:
        names = self._all_names()
        if not names:
            return
        dlg = PickDialog(self, "Стратегии на графике (одна — обычный график, несколько — сравнение)",
                         names, set(self._effective()))
        if dlg.exec():
            sel = dlg.checked()
            self.chosen = sel if sel else None
            self._render()

    # --- отрисовка ------------------------------------------------------
    def _render(self) -> None:
        metric = self.f_metric.key()
        names = self._effective()
        if self.chosen is None:
            self.b_pick.setText("Стратегии: авто (топ-%d)" % AUTO_TOP)
        else:
            self.b_pick.setText(f"Стратегии: {len(self.chosen)}")
        series = analytics.series_by_strategy(self._records, metric, names)
        kind = self.f_type.key()
        empty = ("В истории нет данных для этого типа и периода.\nЗапустите тест на вкладке «Тесты»."
                 if not self._records else
                 "Для выбранной метрики нет измерений." + (
                     " Задержка есть не у всех тестов." if metric == "latency" else ""))
        fixed = (0.0, 100.0) if metric == "success" else None
        self.chart.set_data(series, kind=kind, unit=_UNITS[metric], fixed_range=fixed,
                            floor_zero=metric != "latency", empty_text=empty)
        missing = [n for n in names if n not in series]
        parts = []
        if missing:
            parts.append("Нет измерений этой метрики: " + ", ".join(missing) + ".")
        if self.kind == history.DPI:
            parts.append("DPI-тесты показаны отдельно: их метрики несопоставимы со стандартными.")
        self.note.setText(" ".join(parts))
        self._fill_rank()

    def _fill_rank(self) -> None:
        rows = analytics.ranking(self._records)
        self.rank.setRowCount(len(rows))

        def cell(text, color=None, right=False):
            it = QTableWidgetItem(text)
            it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
            al = Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft
            it.setTextAlignment(int(al.value) | int(Qt.AlignmentFlag.AlignVCenter.value))
            if color:
                it.setForeground(QColor(color))
            return it

        for i, r in enumerate(rows):
            avg = "—" if r.avg_success is None else f"{r.avg_success:.0f}%"
            if r.low_sample and r.avg_success is not None:
                avg += " *"
            err = "—" if r.avg_errors is None else f"{r.avg_errors:.1f}"
            last = "—" if r.latest_pct is None else f"{r.latest_pct:.0f}%"
            vals = [cell(str(i + 1), right=True), cell(r.name), cell(str(r.tests), right=True),
                    cell(avg, theme.AMBER if r.low_sample else None, True), cell(err, right=True),
                    cell(last, right=True),
                    cell(datetime.fromtimestamp(r.last_ts).strftime("%d.%m.%Y %H:%M"))]
            for c, it in enumerate(vals):
                self.rank.setItem(i, c, it)
            self.rank.setRowHeight(i, 34)
        if rows and any(r.low_sample for r in rows):
            extra = "* мало тестов (меньше %d): рейтинг для таких стратегий осторожнее." % analytics.MIN_RELIABLE
            self.note.setText((self.note.text() + " " + extra).strip())
