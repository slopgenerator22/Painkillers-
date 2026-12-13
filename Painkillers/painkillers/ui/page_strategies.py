from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QScrollArea, QVBoxLayout, QWidget)

from ..core import tester
from ..core.strategies import FILTERS, matches_filter, matches_query
from .context import AppContext
from .widgets import PillButton, make_label


class StrategyRow(QFrame):
    def __init__(self, ctx: AppContext, name: str):
        super().__init__()
        self.ctx = ctx
        self.name = name
        self.setObjectName("row")
        self.setMinimumHeight(58)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 8, 14, 8)
        lay.setSpacing(12)
        self.dot = QLabel()
        self.dot.setFixedSize(10, 10)
        lay.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.title = make_label(name, "h")
        self.note = make_label("", "small")
        col.addStretch(1)
        col.addWidget(self.title)
        col.addWidget(self.note)
        col.addStretch(1)
        lay.addLayout(col, 1)
        self.ping = make_label("", "small")
        lay.addWidget(self.ping)
        self.button = PillButton("Запустить", "outline", 34)
        self.button.setMinimumWidth(112)
        self.button.clicked.connect(self._clicked)
        lay.addWidget(self.button)

    def _clicked(self) -> None:
        ctx = self.ctx
        if ctx.is_active and ctx.active_name() == self.name:
            ctx.toggle_power()          # «Запущена» — повторное нажатие останавливает
        else:
            ctx.start_strategy(self.name)

    def update_view(self) -> None:
        ctx = self.ctx
        running = ctx.is_active and ctx.active_name() == self.name
        color = "#e6ff4d" if running else "transparent"
        border = "#e6ff4d" if running else "#9a9a9a"
        self.dot.setStyleSheet(
            f"background: {color}; border: 1px solid {border}; border-radius: 5px;")
        self.note.setText(ctx.strategy_note(self.name))
        p = ctx.strategy_ping(self.name)
        self.ping.setText(f"пинг {p:.0f} мс" if p is not None else "")
        self.button.setText("Запущена" if running else "Запустить")
        self.button.set_variant("primary" if running else "outline")
        self.button.setEnabled(not ctx.locked)
        self.button.setToolTip("Нажмите, чтобы остановить" if running else "")


class StrategiesPage(QWidget):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.rows: dict[str, StrategyRow] = {}
        self._filter: str | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        head = QHBoxLayout()
        head.addWidget(make_label("Стратегии", "title"))
        head.addStretch(1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("поиск: ALT, FAKE, EXP…")
        self.search.setFixedSize(250, 42)
        self.search.textChanged.connect(self._apply_filter)
        head.addWidget(self.search, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(head)

        self.pills_row = QHBoxLayout()
        self.pills_row.setSpacing(8)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.pill_all = self._pill("Все", None)
        self.pill_all.setChecked(True)
        self.pills: dict[str | None, PillButton] = {None: self.pill_all}
        for label, _fn in FILTERS:
            self.pills[label] = self._pill(label, label)
        self.pills_row.addStretch(1)
        root.addLayout(self.pills_row)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        self.list_lay = QVBoxLayout(holder)
        self.list_lay.setContentsMargins(0, 0, 6, 0)
        self.list_lay.setSpacing(8)
        self.empty = make_label("Ничего не найдено", "muted", align=Qt.AlignmentFlag.AlignCenter)
        self.empty.hide()
        self.list_lay.addWidget(self.empty)
        self.list_lay.addStretch(1)
        self.scroll.setWidget(holder)
        root.addWidget(self.scroll, 1)

        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        self.b_tests = PillButton("Запустить тесты всех стратегий", "primary", 46)
        self.b_tests.clicked.connect(self._run_all_tests)
        self.b_install = PillButton("Поставить на автозапуск", "outline", 46)
        self.b_install.clicked.connect(lambda: ctx.install_service())
        bottom.addWidget(self.b_tests, 3)
        bottom.addWidget(self.b_install, 2)
        root.addLayout(bottom)

        ctx.strategies_changed.connect(self.refresh)
        ctx.status_changed.connect(self.refresh)
        ctx.lock_changed.connect(self.refresh)
        self._build_rows()
        self.refresh()

    def _pill(self, text: str, key: str | None) -> PillButton:
        b = PillButton(text, "filter", 34)
        b.setCheckable(True)
        self.group.addButton(b)
        b.clicked.connect(lambda _=False, k=key: self._set_filter(k))
        self.pills_row.addWidget(b)
        return b

    def _build_rows(self) -> None:
        for s in self.ctx.strategies:
            row = StrategyRow(self.ctx, s.name)
            self.rows[s.name] = row
            self.list_lay.insertWidget(self.list_lay.count() - 2, row)
        total = len(self.ctx.strategies)
        self.pill_all.setText(f"Все · {total}")
        # фильтры без единого совпадения остаются видимыми, как в макете, но неактивными
        for label, _fn in FILTERS:
            n = sum(1 for s in self.ctx.strategies if matches_filter(s, label))
            self.pills[label].setEnabled(n > 0)
            self.pills[label].setToolTip(f"Найдено: {n}")

    def _set_filter(self, key: str | None) -> None:
        self._filter = key
        self._apply_filter()

    def _apply_filter(self) -> None:
        q = self.search.text()
        shown = 0
        for s in self.ctx.strategies:
            row = self.rows.get(s.name)
            if not row:
                continue
            vis = matches_filter(s, self._filter) and matches_query(s, q)
            row.setVisible(vis)
            shown += vis
        self.empty.setVisible(shown == 0)

    def refresh(self, *_args) -> None:
        for row in self.rows.values():
            row.update_view()
        locked = self.ctx.locked
        self.b_tests.setEnabled(not locked and bool(self.rows))
        self.b_install.setEnabled(not locked and bool(self.rows))

    def _run_all_tests(self) -> None:
        self.ctx.go_tab.emit(self.ctx.TAB_TESTS)
        self.ctx.run_tests(tester.STANDARD, None)
