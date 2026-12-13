from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QButtonGroup, QHBoxLayout, QLabel, QMainWindow, QStackedWidget,
                               QVBoxLayout, QWidget)

from ..core.constants import APP_NAME
from .context import AppContext
from .page_home import HomePage
from .page_service import ServicePage
from .page_strategies import StrategiesPage
from .page_tests import TestsPage
from .widgets import PillButton, make_label, notify

TABS = ["Главная", "Стратегии", "Сервис", "Тесты"]


class MainWindow(QMainWindow):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        ctx.window = self
        self.setWindowTitle(APP_NAME)
        self.resize(880, 560)
        self.setMinimumSize(760, 520)

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(24, 16, 24, 10)
        root.setSpacing(12)

        nav = QHBoxLayout()
        nav.setSpacing(8)
        nav.addStretch(1)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.nav_buttons: list[PillButton] = []
        for i, title in enumerate(TABS):
            b = PillButton(title, "nav", 34)
            b.setCheckable(True)
            b.setMinimumWidth(96)
            b.clicked.connect(lambda _=False, idx=i: self.set_tab(idx))
            self.group.addButton(b)
            self.nav_buttons.append(b)
            nav.addWidget(b)
        nav.addStretch(1)
        root.addLayout(nav)

        self.stack = QStackedWidget()
        self.pages = [HomePage(ctx), StrategiesPage(ctx), ServicePage(ctx), TestsPage(ctx)]
        for p in self.pages:
            self.stack.addWidget(p)
        root.addWidget(self.stack, 1)

        self.footer = QLabel(ctx.footer_text())
        self.footer.setProperty("role", "small")
        self.footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self.footer)

        ctx.go_tab.connect(self.set_tab)
        ctx.update_found.connect(lambda _v: self.footer.setText(ctx.footer_text()))
        self.set_tab(0)

    def set_tab(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        self.nav_buttons[idx].setChecked(True)

    def show_startup_problems(self) -> None:
        problems = self.ctx.startup_problems()
        for p in problems:
            self.ctx.log("error", p)
        if problems:
            QTimer.singleShot(300, lambda: notify(self, "Нужно обратить внимание",
                                                  "\n\n".join(problems)))
