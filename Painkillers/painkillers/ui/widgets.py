"""Небольшой набор виджетов в стиле макета: пилюли, карточки, чипы."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton,
                               QVBoxLayout, QWidget)


def repolish(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)
    w.update()


def make_label(text: str = "", role: str | None = None, tone: str | None = None,
               wrap: bool = False, align: Qt.AlignmentFlag | None = None) -> QLabel:
    lab = QLabel(text)
    if role:
        lab.setProperty("role", role)
    if tone:
        lab.setProperty("tone", tone)
    lab.setWordWrap(wrap)
    if align is not None:
        lab.setAlignment(align)
    return lab


def set_tone(label: QLabel, tone: str | None) -> None:
    label.setProperty("tone", tone)
    repolish(label)


class PillButton(QPushButton):
    """Полностью скруглённая кнопка. variant: outline | primary | lime | danger | nav | filter | chip."""

    def __init__(self, text: str = "", variant: str = "outline", height: int = 42,
                 parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setProperty("variant", variant)
        self.setFixedHeight(height)
        self.setStyleSheet(f"border-radius: {height // 2}px;")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def set_variant(self, variant: str) -> None:
        if self.property("variant") != variant:
            self.setProperty("variant", variant)
            repolish(self)


class Chip(QLabel):
    """Овальная метка-состояние. state: on (лайм) | off (серая) | bad (коралловая рамка)."""

    def __init__(self, text: str = "", state: str = "off", height: int = 30,
                 parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setFixedHeight(height)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet(f"border-radius: {height // 2}px; padding: 0 14px;")
        self.setProperty("chip", state)

    def set_chip(self, text: str, state: str) -> None:
        self.setText(text)
        if self.property("chip") != state:
            self.setProperty("chip", state)
            repolish(self)


class Card(QFrame):
    def __init__(self, parent: QWidget | None = None, object_name: str = "card"):
        super().__init__(parent)
        self.setObjectName(object_name)


class ClickableCard(Card):
    clicked = Signal()

    def __init__(self, parent: QWidget | None = None, object_name: str = "card"):
        super().__init__(parent, object_name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._enabled_click = True

    def set_clickable(self, on: bool) -> None:
        self._enabled_click = on
        self.setCursor(Qt.CursorShape.PointingHandCursor if on else Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, ev):  # noqa: N802 (Qt API)
        if (self._enabled_click and ev.button() == Qt.MouseButton.LeftButton
                and self.rect().contains(ev.position().toPoint())):
            self.clicked.emit()
        super().mouseReleaseEvent(ev)


class ToggleCard(ClickableCard):
    """Карточка настройки: заголовок + пояснение слева, чип состояния справа."""

    def __init__(self, title: str, subtitle: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setMinimumHeight(60)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(22, 10, 18, 10)
        left = QVBoxLayout()
        left.setSpacing(1)
        self.title = make_label(title, "h")
        self.subtitle = make_label(subtitle, "small")
        left.addStretch(1)
        left.addWidget(self.title)
        left.addWidget(self.subtitle)
        left.addStretch(1)
        lay.addLayout(left, 1)
        self.chip = Chip("", "off", 30)
        self.chip.setMinimumWidth(64)
        lay.addWidget(self.chip, 0, Qt.AlignmentFlag.AlignVCenter)

    def set_state(self, chip_text: str, on: bool, subtitle: str | None = None) -> None:
        self.chip.set_chip(chip_text, "on" if on else "off")
        if subtitle is not None:
            self.subtitle.setText(subtitle)


class MetricCard(ClickableCard):
    def __init__(self, caption: str, tone: str, parent: QWidget | None = None):
        super().__init__(parent, "metric")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(4)
        self.caption = make_label(caption.upper(), "caps")
        self.value = make_label("—", "big", tone)
        lay.addWidget(self.caption)
        lay.addWidget(self.value)
        lay.addStretch(1)
        self.setMinimumWidth(150)

    def set_value(self, text: str) -> None:
        self.value.setText(text)


class PowerButton(QPushButton):
    SIZE = 128

    def __init__(self, parent: QWidget | None = None):
        super().__init__("Выкл.", parent)
        self.setObjectName("power")
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setStyleSheet(f"border-radius: {self.SIZE // 2}px;")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setProperty("on", "false")

    def set_on(self, on: bool) -> None:
        self.setProperty("on", "true" if on else "false")
        self.setText("Вкл." if on else "Выкл.")
        repolish(self)


# --- диалоги ---------------------------------------------------------------
def _box(parent: QWidget | None, title: str, text: str) -> QMessageBox:
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    box.setIcon(QMessageBox.Icon.NoIcon)
    box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return box


def ask(parent: QWidget | None, title: str, text: str, yes: str = "Да",
        no: str = "Отмена") -> bool:
    box = _box(parent, title, text)
    b_yes = box.addButton(yes, QMessageBox.ButtonRole.AcceptRole)
    b_no = box.addButton(no, QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(b_no)
    box.exec()
    return box.clickedButton() is b_yes


def notify(parent: QWidget | None, title: str, text: str) -> None:
    box = _box(parent, title, text)
    box.addButton("OK", QMessageBox.ButtonRole.AcceptRole)
    box.exec()


# --- журнал и выбор из списка ------------------------------------------------
from html import escape  # noqa: E402

from PySide6.QtWidgets import (QDialog, QListWidget, QListWidgetItem,  # noqa: E402
                               QTextEdit)

LOG_COLORS = {"ok": "#e6ff4d", "warn": "#ffc46b", "error": "#ff8a7a",
              "info": "#f2f2f2", "cmd": "#9a9a9a"}


class LogView(QTextEdit):
    """Панель журнала: подсвечивает уровни, держит не больше ~1500 строк."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("log")
        self.setReadOnly(True)
        self.document().setMaximumBlockCount(1500)
        self.setPlaceholderText("Журнал: последние действия будут показываться здесь.")
        self.setFrameShape(QFrame.Shape.NoFrame)

    def add(self, stamp: str, level: str, text: str) -> None:
        color = LOG_COLORS.get(level, "#9a9a9a")
        self.append(f'<span style="color:#5c5c5c">{escape(stamp)}</span> '
                    f'<span style="color:{color}">{escape(text)}</span>')
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())

    def fill(self, entries) -> None:
        self.clear()
        for stamp, level, text in entries[-300:]:
            self.add(stamp, level, text)


class PickDialog(QDialog):
    """Выбор нескольких пунктов из списка (стратегии для тестов)."""

    def __init__(self, parent: QWidget | None, title: str, items: list[str], checked: set[str]):
        super().__init__(parent)
        self.setObjectName("picker")
        self.setWindowTitle(title)
        self.resize(460, 480)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 20, 20, 18)
        lay.setSpacing(12)
        lay.addWidget(make_label(title, "h"))
        self.list = QListWidget()
        for name in items:
            it = QListWidgetItem(name)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if name in checked else Qt.CheckState.Unchecked)
            self.list.addItem(it)
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        b_all = PillButton("Все", "outline", 34)
        b_none = PillButton("Сбросить", "outline", 34)
        b_all.clicked.connect(lambda: self._set_all(True))
        b_none.clicked.connect(lambda: self._set_all(False))
        row.addWidget(b_all)
        row.addWidget(b_none)
        row.addStretch(1)
        b_cancel = PillButton("Отмена", "outline", 34)
        b_ok = PillButton("Готово", "primary", 34)
        b_cancel.clicked.connect(self.reject)
        b_ok.clicked.connect(self.accept)
        row.addWidget(b_cancel)
        row.addWidget(b_ok)
        lay.addLayout(row)

    def _set_all(self, on: bool) -> None:
        state = Qt.CheckState.Checked if on else Qt.CheckState.Unchecked
        for i in range(self.list.count()):
            self.list.item(i).setCheckState(state)

    def checked(self) -> list[str]:
        return [self.list.item(i).text() for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.CheckState.Checked]
