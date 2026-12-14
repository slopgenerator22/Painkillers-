from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QButtonGroup, QHBoxLayout, QLabel, QMainWindow, QStackedWidget,
                               QVBoxLayout, QWidget)

from ..core.constants import APP_NAME
from .context import AppContext
from ..core import errlog
from .page_history import HistoryPage
from .page_home import HomePage
from .page_service import ServicePage
from .page_stats import StatsPage
from .page_strategies import StrategiesPage
from .page_tests import TestsPage
from .widgets import PillButton, make_label, notify

TABS = ["Главная", "Стратегии", "Сервис", "Тесты", "История", "Статистика"]


def _guarded(factory, ctx: AppContext, title: str) -> QWidget:
    """Строит страницу; если она упала при создании, показывает сообщение вместо краха окна."""
    try:
        return factory(ctx)
    except Exception as e:  # noqa: BLE001
        errlog.report(e, f"page:{title}")
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addStretch(1)
        lay.addWidget(make_label(f"Раздел «{title}» не удалось открыть.", "h",
                                 align=Qt.AlignmentFlag.AlignCenter))
        lay.addWidget(make_label(f"{e}\nПодробности — в errors.log в папке данных Painkillers.",
                                 "small", wrap=True, align=Qt.AlignmentFlag.AlignCenter))
        lay.addStretch(1)
        return w


class MainWindow(QMainWindow):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        ctx.window = self
        self.setWindowTitle(APP_NAME)
        self.resize(960, 640)
        self.setMinimumSize(820, 560)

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
            b.setMinimumWidth(88)
            b.clicked.connect(lambda _=False, idx=i: self.set_tab(idx))
            self.group.addButton(b)
            self.nav_buttons.append(b)
            nav.addWidget(b)
        nav.addStretch(1)
        root.addLayout(nav)

        self.stack = QStackedWidget()
        self.pages = [HomePage(ctx), StrategiesPage(ctx), ServicePage(ctx), TestsPage(ctx),
                      _guarded(HistoryPage, ctx, "История"), _guarded(StatsPage, ctx, "Статистика")]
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

    def nativeEvent(self, event_type, message):  # noqa: N802 (Qt API)
        """Windows завершает сеанс: WM_QUERYENDSESSION (0x11) / WM_ENDSESSION (0x16)."""
        try:
            if bytes(event_type) == b"windows_generic_MSG":
                import ctypes
                from ctypes import wintypes
                msg = wintypes.MSG.from_address(int(message))
                if msg.message in (0x0011, 0x0016):
                    self.ctx.on_windows_shutdown()
        except Exception:  # noqa: BLE001 - не Windows или другой формат события
            pass
        return super().nativeEvent(event_type, message)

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
