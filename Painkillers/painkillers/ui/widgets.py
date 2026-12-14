"""Небольшой набор виджетов в стиле макета: пилюли, карточки, чипы."""
from __future__ import annotations

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen,
                           QRadialGradient)
from PySide6.QtWidgets import (QAbstractButton, QFrame, QHBoxLayout, QLabel, QMessageBox,
                               QVBoxLayout, QWidget)

from ..core import errlog
from . import theme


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


# Горизонтальные отступы кнопок по вариантам (как раньше в QSS).
_PAD = {"nav": 44, "filter": 32, "chip": 28, "chip_on": 28}

# Флаг выравнивания как целое число: drawText принимает int, а смешивать enum-типы Qt нельзя.
_ALIGN_CENTER = int(getattr(Qt.AlignmentFlag.AlignCenter, "value", Qt.AlignmentFlag.AlignCenter))


def _pill_colors(variant: str, checked: bool, enabled: bool, hover: bool):
    """Возвращает (фон, текст, рамка); None — без заливки/рамки."""
    T, BLACK = theme.TEXT, "#000000"
    if variant == "primary":
        if not enabled:
            return "#3a3a3a", "#777777", "#3a3a3a"
        return ("#ffffff" if hover else T), BLACK, T
    if variant == "lime":
        if not enabled:
            return "#3a3a3a", "#777777", "#3a3a3a"
        return theme.LIME, BLACK, theme.LIME
    if variant == "danger":
        if not enabled:
            return None, "#6b4a44", "#3a2a27"
        return ("#2a1a17" if hover else None), theme.CORAL, theme.CORAL
    if variant == "chip":
        return theme.CHIP, ("#5c5c5c" if not enabled else T), None
    if variant == "chip_on":
        return theme.LIME, BLACK, None
    # outline / nav / filter
    if checked and variant == "nav":
        return T, BLACK, T
    if checked and variant == "filter":
        return theme.LIME, BLACK, theme.LIME
    if not enabled:
        return None, "#5c5c5c", "#2e2e2e"
    return None, T, (T if hover else theme.BORDER)


class PillButton(QAbstractButton):
    """Полностью скруглённая кнопка. variant: outline | primary | lime | danger | nav | filter | chip.

    Рисуется вручную (QPainter), поэтому радиус всегда равен половине высоты
    и не зависит от того, как Qt применяет QSS к кнопкам.
    """

    def __init__(self, text: str = "", variant: str = "outline", height: int = 42,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.setText(text)
        self.setProperty("variant", variant)
        self.setFixedHeight(height)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def set_variant(self, variant: str) -> None:
        if self.property("variant") != variant:
            self.setProperty("variant", variant)
            self.update()

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt API)
        pad = _PAD.get(str(self.property("variant")), 40)
        return QSize(self.fontMetrics().horizontalAdvance(self.text()) + pad, self.height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt API)
        return self.sizeHint()

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt API)
        p = QPainter(self)
        try:
            variant = str(self.property("variant") or "outline")
            bg, fg, border = _pill_colors(variant, self.isChecked(), self.isEnabled(),
                                          self.underMouse())
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            radius = rect.height() / 2
            p.setBrush(QBrush(QColor(bg)) if bg else QBrush(Qt.BrushStyle.NoBrush))
            p.setPen(QPen(QColor(border), 1) if border else QPen(Qt.PenStyle.NoPen))
            p.drawRoundedRect(rect, radius, radius)
            p.setPen(QPen(QColor(fg)))
            p.setFont(self.font())
            text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight,
                                                 max(10, self.width() - 16))
            p.drawText(QRectF(self.rect()), _ALIGN_CENTER, text)
        except Exception as e:  # noqa: BLE001 - кнопка не должна ронять окно
            errlog.report(e, "PillButton.paintEvent")
        finally:
            p.end()


class MenuButton(PillButton):
    """Кнопка-фильтр с выпадающим списком: «Тип: DPI». Подсвечена, если выбрано не значение по умолчанию."""

    changed = Signal(str)

    def __init__(self, title: str, options: list[tuple[str, str]], current: str | None = None,
                 height: int = 34, parent: QWidget | None = None):
        super().__init__("", "outline", height, parent)
        self._title = title
        self._options = options
        self._default = options[0][0] if options else ""
        self._key = current if current is not None else self._default
        self.clicked.connect(self._popup)
        self._refresh()

    def key(self) -> str:
        return self._key

    def set_options(self, options: list[tuple[str, str]]) -> None:
        self._options = options
        self._default = options[0][0] if options else ""
        if self._key not in {k for k, _ in options}:
            self._key = self._default
        self._refresh()

    def set_key(self, key: str, emit: bool = False) -> None:
        if key != self._key:
            self._key = key
            self._refresh()
            if emit:
                self.changed.emit(key)

    def _label(self) -> str:
        for k, v in self._options:
            if k == self._key:
                return v
        return ""

    def _refresh(self) -> None:
        self.setText(f"{self._title}: {self._label()}")
        self.set_variant("filter")
        self.setCheckable(True)
        self.setChecked(self._key != self._default)
        self.updateGeometry()
        self.update()

    def _popup(self) -> None:
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        for k, v in self._options:
            act = menu.addAction(("●  " if k == self._key else "     ") + v)
            act.setData(k)
        chosen = menu.exec(self.mapToGlobal(self.rect().bottomLeft()))
        # исполнение меню сбрасывает checked у кнопки, поэтому состояние обновляем всегда
        if chosen is not None and chosen.data() != self._key:
            self._key = str(chosen.data())
            self._refresh()
            self.changed.emit(self._key)
        else:
            self._refresh()

    def nextCheckState(self) -> None:  # noqa: N802 - клик не переключает флажок сам
        pass


class IconButton(QAbstractButton):
    """Маленькая круглая кнопка-иконка, нарисованная вручную: star | dots."""

    def __init__(self, kind: str, size: int = 30, parent: QWidget | None = None):
        super().__init__(parent)
        self.kind = kind
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        if kind == "star":
            self.setCheckable(True)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        import math
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            r = QRectF(self.rect())
            if self.underMouse() and self.isEnabled():
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor(theme.CHIP)))
                p.drawEllipse(r.adjusted(1, 1, -1, -1))
            c = r.center()
            if self.kind == "star":
                on = self.isChecked()
                col = QColor(theme.LIME if on else "#7a7a7a")
                path = QPainterPath()
                ro, ri = r.width() * 0.32, r.width() * 0.14
                for i in range(10):
                    ang = -math.pi / 2 + i * math.pi / 5
                    rad = ro if i % 2 == 0 else ri
                    pt = QPointF(c.x() + rad * math.cos(ang), c.y() + rad * math.sin(ang))
                    path.moveTo(pt) if i == 0 else path.lineTo(pt)
                path.closeSubpath()
                p.setPen(QPen(col, 1.4))
                p.setBrush(QBrush(col) if on else QBrush(Qt.BrushStyle.NoBrush))
                p.drawPath(path)
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor(theme.TEXT if self.underMouse() else theme.MUTED)))
                for dx in (-6, 0, 6):
                    p.drawEllipse(QPointF(c.x() + dx, c.y()), 1.8, 1.8)
        except Exception as e:  # noqa: BLE001
            errlog.report(e, "IconButton.paintEvent")
        finally:
            p.end()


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
        self.setProperty("clickable", "true")
        self._enabled_click = True

    def set_clickable(self, on: bool) -> None:
        self._enabled_click = on
        self.setCursor(Qt.CursorShape.PointingHandCursor if on else Qt.CursorShape.ArrowCursor)
        value = "true" if on else "false"
        if self.property("clickable") != value:
            self.setProperty("clickable", value)
            repolish(self)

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


class Sparkline(QWidget):
    """Мини-график последних значений пинга: линия с мягкой заливкой и точкой на конце."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFixedHeight(30)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._values: list[float] = []
        self._tone = "lime"

    def set_data(self, values, tone: str = "lime") -> None:
        self._values = [float(v) for v in values]
        self._tone = tone
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt API)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        vals = self._values
        if len(vals) < 2:
            p.setPen(QPen(QColor("#4a4a4a"), 1, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(1, h - 3), QPointF(w - 1, h - 3))
            p.end()
            return
        color = QColor(theme.TONE_COLORS.get(self._tone, theme.LIME))
        lo, hi = min(vals), max(vals)
        span = max(hi - lo, 10.0)  # ровная линия остаётся ровной, шум не раздувается
        n = len(vals)
        pts = []
        for i, v in enumerate(vals):
            x = 1 + i * (w - 2) / (n - 1)
            y = (h - 4) - (v - lo) / span * (h - 10)
            pts.append(QPointF(x, y))
        line = QPainterPath(pts[0])
        for pt in pts[1:]:
            line.lineTo(pt)
        area = QPainterPath(line)
        area.lineTo(QPointF(pts[-1].x(), h))
        area.lineTo(QPointF(pts[0].x(), h))
        area.closeSubpath()
        grad = QLinearGradient(0, 0, 0, h)
        top = QColor(color)
        top.setAlphaF(0.28)
        bottom = QColor(color)
        bottom.setAlphaF(0.0)
        grad.setColorAt(0.0, top)
        grad.setColorAt(1.0, bottom)
        p.fillPath(area, QBrush(grad))
        pen = QPen(color, 1.6)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(line)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(pts[-1], 2.6, 2.6)
        p.end()


class MetricCard(ClickableCard):
    def __init__(self, caption: str, tone: str, parent: QWidget | None = None,
                 spark: bool = False):
        super().__init__(parent, "metric")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(4)
        self.caption = make_label(caption.upper(), "caps")
        self.value = make_label("—", "big", tone)
        lay.addWidget(self.caption)
        lay.addWidget(self.value)
        self.spark = Sparkline() if spark else None
        if self.spark is not None:
            lay.addWidget(self.spark)
        lay.addStretch(1)
        self.setMinimumWidth(150)

    def set_value(self, text: str) -> None:
        self.value.setText(text)

    def set_spark(self, values, tone: str = "lime") -> None:
        if self.spark is not None:
            self.spark.set_data(values, tone)


class PowerButton(QAbstractButton):
    """Круглая кнопка запуска/остановки с «пульсом».

    Кнопка рисуется вручную, поэтому круг всегда идеально круглый. Когда обход
    включён, от кнопки расходится кольцо в такт пингу: чем выше пинг, тем медленнее
    ритм, а цвет кольца и свечения показывает качество (лайм / янтарь / коралл).
    Вокруг круга оставлено поле для кольца, клик принимается только внутри круга.
    """
    SIZE = 140
    DIAMETER = 100

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setText("Выкл.")
        self.setObjectName("power")
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setProperty("on", "false")
        self._pulse_on = False
        self._period = 1.6
        self._tone = "lime"
        self._phase = 0.0
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setInterval(33)  # ~30 кадров/с
        self._timer.timeout.connect(self._tick)

    # --- состояние ---------------------------------------------------------
    def set_on(self, on: bool) -> None:
        self.setProperty("on", "true" if on else "false")
        self.setText("Вкл." if on else "Выкл.")
        self.update()

    def set_pulse(self, active: bool, period: float = 1.6, tone: str = "lime") -> None:
        """Включает/выключает пульс; period — секунд на один удар, tone — цвет кольца."""
        self._period = max(0.3, float(period))
        self._tone = tone
        if active and not self._pulse_on:
            self._pulse_on = True
            self._phase = 0.0
            self._start_timer()
        elif not active and self._pulse_on:
            self._pulse_on = False
            self._timer.stop()
        self.update()

    def _start_timer(self) -> None:
        if self._pulse_on and self.isVisible() and not self._timer.isActive():
            self._clock.start()
            self._timer.start()

    def _tick(self) -> None:
        dt = min(self._clock.restart() / 1000.0, 0.2)  # после паузы не перескакиваем
        self._phase = (self._phase + dt / self._period) % 1.0
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().showEvent(event)
        self._start_timer()

    def hideEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().hideEvent(event)
        self._timer.stop()  # вкладка скрыта — анимация не нужна

    def hitButton(self, pos) -> bool:  # noqa: N802 (Qt API)
        c = QPointF(self.width() / 2, self.height() / 2)
        dx, dy = pos.x() - c.x(), pos.y() - c.y()
        return dx * dx + dy * dy <= (self.DIAMETER / 2) ** 2

    # --- отрисовка ---------------------------------------------------------
    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt API)
        p = QPainter(self)
        try:
            self._paint(p)
        except Exception as e:  # noqa: BLE001
            errlog.report(e, "PowerButton.paintEvent")
            self._paint_plain(p)  # запасной вариант: просто круг с подписью
        finally:
            p.end()

    def _colors(self) -> tuple[str, str]:
        on = self.property("on") == "true"
        if not self.isEnabled():
            return "#3a3a3a", "#777777"
        if on:
            return theme.LIME, "#000000"
        return ("#ffffff" if self.underMouse() else theme.TEXT), "#000000"

    def _paint_plain(self, p: QPainter) -> None:
        try:
            bg, fg = self._colors()
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setPen(QPen(Qt.PenStyle.NoPen))
            p.setBrush(QBrush(QColor(bg)))
            d = self.DIAMETER
            p.drawEllipse(QRectF((self.width() - d) / 2, (self.height() - d) / 2, d, d))
            p.setPen(QPen(QColor(fg)))
            p.drawText(QRectF(self.rect()), _ALIGN_CENTER, self.text())
        except Exception as e:  # noqa: BLE001
            errlog.report(e, "PowerButton.paint_plain")

    def _paint(self, p: QPainter) -> None:
        enabled = self.isEnabled()
        bg, fg = self._colors()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        c = QPointF(self.width() / 2, self.height() / 2)
        r0 = self.DIAMETER / 2
        reach = self.SIZE / 2

        radius = r0
        if self._pulse_on and enabled:
            t = self._phase
            beat = (1.0 - t / 0.22) ** 2 if t < 0.22 else 0.0  # резкий «удар», затем покой
            tone = QColor(theme.TONE_COLORS.get(self._tone, theme.LIME))
            # свечение
            glow = QRadialGradient(c, reach)
            g0 = QColor(tone)
            g0.setAlphaF(0.10 + 0.22 * beat)
            g1 = QColor(tone)
            g1.setAlphaF(0.0)
            glow.setColorAt(0.0, g0)
            glow.setColorAt(r0 / reach, g0)
            glow.setColorAt(1.0, g1)
            p.setPen(QPen(Qt.PenStyle.NoPen))
            p.setBrush(QBrush(glow))
            p.drawEllipse(c, reach, reach)
            # расходящееся кольцо
            ring = QColor(tone)
            ring.setAlphaF(0.65 * (1.0 - t) ** 2)
            p.setPen(QPen(ring, 2.0))
            p.setBrush(QBrush(Qt.BrushStyle.NoBrush))
            rr = r0 + t * (reach - r0 - 2)
            p.drawEllipse(c, rr, rr)
            radius = r0 * (1.0 + 0.04 * beat)

        p.setPen(QPen(Qt.PenStyle.NoPen))
        p.setBrush(QBrush(QColor(bg)))
        p.drawEllipse(c, radius, radius)
        font = QFont(self.font())
        font.setPixelSize(18)
        p.setFont(font)
        p.setPen(QPen(QColor(fg)))
        p.drawText(QRectF(self.rect()), _ALIGN_CENTER, self.text())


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


class EditDialog(QDialog):
    """Диалог с необязательным полем имени и многострочным полем текста (заметки, описание)."""

    def __init__(self, parent: QWidget | None, title: str, text_label: str, text: str = "",
                 name_label: str | None = None, name: str = "", name_placeholder: str = ""):
        super().__init__(parent)
        from PySide6.QtWidgets import QLineEdit, QPlainTextEdit
        self.setObjectName("picker")
        self.setWindowTitle(title)
        self.resize(460, 330 if name_label else 270)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 20, 20, 18)
        lay.setSpacing(10)
        lay.addWidget(make_label(title, "h"))
        self.name_edit = None
        if name_label:
            lay.addWidget(make_label(name_label, "small"))
            self.name_edit = QLineEdit(name)
            self.name_edit.setPlaceholderText(name_placeholder)
            self.name_edit.setFixedHeight(40)
            self.name_edit.setMaxLength(80)
            lay.addWidget(self.name_edit)
        lay.addWidget(make_label(text_label, "small"))
        self.text_edit = QPlainTextEdit(text)
        self.text_edit.setObjectName("raw")
        lay.addWidget(self.text_edit, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        b_cancel = PillButton("Отмена", "outline", 34)
        b_ok = PillButton("Сохранить", "primary", 34)
        b_cancel.clicked.connect(self.reject)
        b_ok.clicked.connect(self.accept)
        row.addWidget(b_cancel)
        row.addWidget(b_ok)
        lay.addLayout(row)

    def values(self) -> tuple[str, str]:
        return (self.name_edit.text().strip() if self.name_edit else "",
                self.text_edit.toPlainText().strip())
