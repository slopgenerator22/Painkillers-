"""Страница «История»: записи тестов (таблица, фильтры, детали) и аналитика (графики, рейтинг)."""
from __future__ import annotations

import time
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QInputDialog,
                               QPlainTextEdit, QStackedWidget, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from ..core import analytics, chartmath, history
from . import theme
from .bg import run_bg
from .context import AppContext
from .page_analytics import AnalyticsPane
from .widgets import Card, MenuButton, PillButton, ask, make_label, notify

_PERIODS = [("all", "всё время"), ("24h", "24 часа"), ("7d", "7 дней"), ("30d", "30 дней")]
_KINDS = [("", "все"), (history.STANDARD, "стандартные"), (history.DPI, "DPI")]
_STATUS_COLORS = {history.OK: theme.LIME, history.PARTIAL: theme.AMBER,
                  history.FAILED: theme.CORAL, history.NO_START: theme.CORAL,
                  history.INTERRUPTED: theme.MUTED, history.INCOMPLETE: theme.MUTED}

# (заголовок, ключ сортировки в БД)
_COLS = [("Стратегия", "strategy"), ("Тип", "kind"), ("Дата", "ts"), ("Успех", "success_pct"),
         ("Ошибки", "bad"), ("Задержка", "latency"), ("Статус", "status")]


def fmt_date(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%d.%m.%Y %H:%M")


class _Item(QTableWidgetItem):
    """Ячейка с числовым ключом (сортировку делает БД, но ключ нужен для отладки/экспорта)."""

    def __init__(self, text: str, color: str | None = None,
                 align: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft):
        super().__init__(text)
        self.setFlags(self.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.setTextAlignment(int(align.value) | int(Qt.AlignmentFlag.AlignVCenter.value))
        if color:
            self.setForeground(QColor(color))


class DetailDialog(QDialog):
    def __init__(self, parent: QWidget | None, rec: history.TestRecord, raw: str | None):
        super().__init__(parent)
        self.setObjectName("picker")
        self.setWindowTitle("Результат теста")
        self.resize(720, 560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(10)
        lay.addWidget(make_label(rec.strategy, "h"))
        lines = [
            f"Тип: {history.KIND_TITLES.get(rec.kind, rec.kind)}   ·   "
            f"Дата: {datetime.fromtimestamp(rec.ts).strftime('%d.%m.%Y %H:%M:%S')}",
            f"Статус: {history.STATUS_TITLES.get(rec.status, rec.status)}   ·   "
            f"Длительность: {chartmath.fmt_duration(rec.duration)}",
            "Успешных проверок: {}   ·   Ошибок: {}   ·   UNSUP: {}".format(
                rec.ok, rec.bad, "—" if rec.unsup is None else rec.unsup),
            "Успех: {}   ·   Средняя задержка: {}".format(
                "—" if rec.success_pct is None else f"{rec.success_pct:.1f}%",
                "—" if rec.latency is None else f"{rec.latency:.0f} мс"),
        ]
        if rec.source != "live":
            lines.append("Источник: перенесено из прежнего формата (исходный вывод не сохранялся)")
        for t in lines:
            lay.addWidget(make_label(t, "small", wrap=True))
        extra = {k: v for k, v in (rec.extra or {}).items() if v not in (None, "", [], {})}
        if extra:
            lay.addWidget(make_label("Дополнительно: " + ", ".join(f"{k}={v}" for k, v in
                                                                  extra.items()), "small", wrap=True))
        box = QPlainTextEdit()
        box.setObjectName("raw")
        box.setReadOnly(True)
        box.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        box.setPlainText(raw or "Исходный вывод теста для этой записи не сохранён.")
        lay.addWidget(box, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        b = PillButton("Закрыть", "primary", 34)
        b.clicked.connect(self.accept)
        row.addWidget(b)
        lay.addLayout(row)


class RecordsPane(QWidget):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.order_by, self.descending = "ts", True
        self._gen = 0
        self._records: list[history.TestRecord] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        # статистика
        stats = QHBoxLayout()
        stats.setSpacing(10)
        self.stat_labels: dict[str, tuple] = {}
        for key, title in (("total", "Тестов"), ("strategies", "Стратегий"),
                           ("success", "Успешных"), ("most", "Чаще всего"), ("best", "Лучшая")):
            card = Card(object_name="metric")
            lay = QVBoxLayout(card)
            lay.setContentsMargins(16, 10, 16, 10)
            lay.setSpacing(0)
            v = make_label("—", "h")
            c = make_label(title, "small")
            lay.addWidget(v)
            lay.addWidget(c)
            stats.addWidget(card, 2 if key in ("most", "best") else 1)
            self.stat_labels[key] = (v, c)
        root.addLayout(stats)

        # фильтры
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.f_strategy = MenuButton("Стратегия", [("", "все")])
        self.f_kind = MenuButton("Тип", _KINDS)
        self.f_period = MenuButton("Период", _PERIODS)
        for w in (self.f_strategy, self.f_kind, self.f_period):
            w.changed.connect(lambda _k: self.reload())
            bar.addWidget(w)
        bar.addStretch(1)
        self.b_limit = PillButton("", "outline", 34)
        self.b_limit.clicked.connect(self._set_limit)
        self.b_del = PillButton("Удалить выбранные", "outline", 34)
        self.b_del.clicked.connect(self._delete_selected)
        self.b_clear = PillButton("Очистить всё", "danger", 34)
        self.b_clear.clicked.connect(self._clear_all)
        for w in (self.b_limit, self.b_del, self.b_clear):
            bar.addWidget(w)
        root.addLayout(bar)

        # таблица / пустое состояние
        self.table = QTableWidget(0, len(_COLS))
        self.table.setHorizontalHeaderLabels([c[0] for c in _COLS])
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        hh = self.table.horizontalHeader()
        hh.setSectionsClickable(True)
        hh.setSortIndicatorShown(True)
        hh.setStretchLastSection(True)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for i in range(1, len(_COLS) - 1):
            hh.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        hh.sectionClicked.connect(self._on_header)
        self.table.itemDoubleClicked.connect(lambda it: self._open(it.row()))
        self.table.itemSelectionChanged.connect(self._sel_changed)
        self.empty = make_label("", "small", wrap=True, align=Qt.AlignmentFlag.AlignCenter)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty)
        root.addWidget(self.stack, 1)
        self.hint = make_label("Двойной щелчок по строке открывает полный вывод теста.", "small")
        root.addWidget(self.hint)

        ctx.history_changed.connect(self.reload)
        self._sync_limit()
        self._sel_changed()
        self.reload()

    # --- данные ---------------------------------------------------------
    def _since(self) -> float | None:
        span = analytics.PERIODS.get(self.f_period.key())
        return None if span is None else time.time() - span

    def reload(self) -> None:
        self._gen += 1
        gen = self._gen
        db = self.ctx.history
        kw = dict(strategies=[self.f_strategy.key()] if self.f_strategy.key() else None,
                  kind=self.f_kind.key() or None, since=self._since(),
                  order_by=self.order_by, descending=self.descending)

        def job():
            return db.query(**kw), db.strategies(), db.count(), db.query()

        self.empty.setText("Загрузка…")
        if not self._records:
            self.stack.setCurrentWidget(self.empty)
        run_bg(self, job, lambda res, err, g=gen: self._loaded(g, res, err))

    def _loaded(self, gen: int, res, err) -> None:
        if gen != self._gen:
            return
        if err is not None or res is None:
            self.empty.setText(f"Не удалось прочитать историю: {err}")
            self.stack.setCurrentWidget(self.empty)
            return
        recs, strategies, total, everything = res
        self._records = recs
        opts = [("", "все")] + [(s, s) for s in strategies]
        self.f_strategy.set_options(opts)
        self._fill_stats(everything)
        self._fill_table(recs, total)

    def _fill_stats(self, recs: list[history.TestRecord]) -> None:
        s = analytics.summarize(recs)
        vals = {
            "total": str(s.total), "strategies": str(s.strategies),
            "success": str(s.successful_runs),
            "most": f"{s.most_tested[0]} ×{s.most_tested[1]}" if s.most_tested else "—",
            "best": f"{s.best[0]}" if s.best else "—",
        }
        for k, text in vals.items():
            lab = self.stat_labels[k][0]
            lab.setText(text)
            lab.setToolTip(text)
        if s.best:
            self.stat_labels["best"][1].setText(f"Лучшая · оценка {s.best[1]:.0f}% · {s.best[2]} тест.")
        else:
            self.stat_labels["best"][1].setText("Лучшая")

    def _fill_table(self, recs: list[history.TestRecord], total: int) -> None:
        self.table.setRowCount(0)
        if not recs:
            filtered = total > 0
            self.empty.setText(
                "По выбранным фильтрам записей нет. Измените фильтры."
                if filtered else
                "История пока пуста.\nЗапустите проверку на вкладке «Тесты» — результаты "
                "появятся здесь автоматически.")
            self.stack.setCurrentWidget(self.empty)
            self._sel_changed()
            return
        self.table.setRowCount(len(recs))
        for r, rec in enumerate(recs):
            pct = "—" if rec.success_pct is None else f"{rec.success_pct:.0f}%"
            lat = "—" if rec.latency is None else f"{rec.latency:.0f} мс"
            err = "—" if rec.status == history.NO_START else str(rec.bad)
            cells = [
                _Item(rec.strategy),
                _Item(history.KIND_TITLES.get(rec.kind, rec.kind)),
                _Item(fmt_date(rec.ts)),
                _Item(pct, align=Qt.AlignmentFlag.AlignRight),
                _Item(err, align=Qt.AlignmentFlag.AlignRight),
                _Item(lat, align=Qt.AlignmentFlag.AlignRight),
                _Item(history.STATUS_TITLES.get(rec.status, rec.status),
                      _STATUS_COLORS.get(rec.status)),
            ]
            cells[0].setData(Qt.ItemDataRole.UserRole, rec.id)
            for c, it in enumerate(cells):
                self.table.setItem(r, c, it)
            self.table.setRowHeight(r, 38)
        hh = self.table.horizontalHeader()
        idx = [c[1] for c in _COLS].index(self.order_by) if self.order_by in [c[1] for c in _COLS] else 2
        hh.setSortIndicator(idx, Qt.SortOrder.DescendingOrder if self.descending
                            else Qt.SortOrder.AscendingOrder)
        self.stack.setCurrentWidget(self.table)
        self._sel_changed()

    # --- действия -------------------------------------------------------
    def _on_header(self, col: int) -> None:
        key = _COLS[col][1]
        if key == self.order_by:
            self.descending = not self.descending
        else:
            self.order_by, self.descending = key, key in ("ts", "success_pct", "bad")
        self.reload()

    def _selected_ids(self) -> list[int]:
        rows = sorted({i.row() for i in self.table.selectedItems()})
        ids = []
        for r in rows:
            it = self.table.item(r, 0)
            if it is not None and it.data(Qt.ItemDataRole.UserRole) is not None:
                ids.append(int(it.data(Qt.ItemDataRole.UserRole)))
        return ids

    def _sel_changed(self) -> None:
        self.b_del.setEnabled(bool(self._selected_ids()))
        self.b_clear.setEnabled(self.table.rowCount() > 0 or self.ctx.history.count() > 0)

    def _open(self, row: int) -> None:
        it = self.table.item(row, 0)
        if it is None:
            return
        got = self.ctx.history.get(int(it.data(Qt.ItemDataRole.UserRole)))
        if not got:
            notify(self, "История", "Запись уже удалена.")
            self.reload()
            return
        DetailDialog(self, got[0], got[1]).exec()

    def _delete_selected(self) -> None:
        ids = self._selected_ids()
        if not ids:
            return
        if not ask(self, "Удалить записи", f"Удалить выбранные записи: {len(ids)}?\n"
                   "Действие нельзя отменить.", "Удалить"):
            return
        self.ctx.history.delete(ids)
        self.ctx.history_changed.emit()

    def _clear_all(self) -> None:
        n = self.ctx.history.count()
        if not n:
            return
        if not ask(self, "Очистить историю", f"Удалить всю историю тестов ({n} записей)?\n"
                   "Это действие нельзя отменить.", "Очистить"):
            return
        self.ctx.history.clear()
        self.ctx.history_changed.emit()

    def _sync_limit(self) -> None:
        self.b_limit.setText(f"Лимит: {self.ctx.history.limit}")
        self.b_limit.setFixedWidth(self.b_limit.sizeHint().width())

    def _set_limit(self) -> None:
        cur = self.ctx.history.limit
        val, ok = QInputDialog.getInt(self, "Лимит истории",
                                      "Сколько записей хранить (старые удаляются первыми):",
                                      cur, 10, 100000, 100)
        if not ok:
            return
        if val < self.ctx.history.count() and not ask(
                self, "Лимит истории", f"Записей больше, чем {val}: самые старые будут удалены. "
                "Продолжить?", "Продолжить"):
            return
        self.ctx.history.set_limit(val)
        self.ctx.config.set("history_limit", val)
        self._sync_limit()
        self.ctx.history_changed.emit()


class HistoryPage(QWidget):
    def __init__(self, ctx: AppContext):
        super().__init__()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(make_label("История", "title"))
        head.addStretch(1)
        self.b_rec = PillButton("Записи", "filter", 34)
        self.b_an = PillButton("Аналитика", "filter", 34)
        self.stack = QStackedWidget()
        self.records = RecordsPane(ctx)
        self.analytics = AnalyticsPane(ctx)
        self.stack.addWidget(self.records)
        self.stack.addWidget(self.analytics)
        for i, b in enumerate((self.b_rec, self.b_an)):
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, idx=i: self._show(idx))
            head.addWidget(b)
        root.addLayout(head)
        root.addWidget(self.stack, 1)
        self._show(0)

    def _show(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        self.b_rec.setChecked(idx == 0)
        self.b_an.setChecked(idx == 1)
        if idx == 1:
            self.analytics.reload()
