"""Графики на QPainter: линия / точки / столбцы, несколько рядов, подсказки при наведении."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..core import chartmath, errlog
from . import theme

SERIES_COLORS = ["#e6ff4d", "#7ad7ff", "#ff8a7a", "#b79cff", "#ffc46b", "#6ee7b7", "#ff9de1",
                 "#f2f2f2"]
_AL = lambda a: int(getattr(a, "value", a))  # noqa: E731 - int-флаги для drawText
_LEFT = _AL(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
_RIGHT = _AL(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
_CENTER = _AL(Qt.AlignmentFlag.AlignCenter)
_TOP_CENTER = _AL(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)


class ChartWidget(QWidget):
    """series: {имя: [(ts, значение)]}. kind: line | points | bars."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setMinimumHeight(220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.series: dict[str, list[tuple[float, float]]] = {}
        self.kind = "line"
        self.unit = ""
        self.fixed_range: tuple[float, float] | None = None
        self.floor_zero = True
        self.empty_text = "Нет данных за выбранный период"
        self.loading = False
        self._hit: list[tuple[float, float, object]] = []
        self._hover: tuple[float, float, object] | None = None
        self._colors: dict[str, str] = {}

    # --- данные ---------------------------------------------------------
    def set_data(self, series, *, kind: str, unit: str = "",
                 fixed_range: tuple[float, float] | None = None, floor_zero: bool = True,
                 empty_text: str | None = None) -> None:
        self.series = {k: v for k, v in series.items() if v}
        self.kind, self.unit = kind, unit
        self.fixed_range, self.floor_zero = fixed_range, floor_zero
        if empty_text:
            self.empty_text = empty_text
        self._colors = {n: SERIES_COLORS[i % len(SERIES_COLORS)]
                        for i, n in enumerate(sorted(self.series, key=str.lower))}
        self._hover = None
        self.loading = False
        self.update()

    def set_loading(self, on: bool) -> None:
        self.loading = on
        self.update()

    def color_of(self, name: str) -> str:
        return self._colors.get(name, SERIES_COLORS[0])

    # --- события --------------------------------------------------------
    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        pos = ev.position()
        self._hover = chartmath.nearest_point(self._hit, pos.x(), pos.y(),
                                              30.0 if self.kind == "bars" else 20.0)
        self.update()

    def leaveEvent(self, _ev) -> None:  # noqa: N802
        self._hover = None
        self.update()

    # --- отрисовка ------------------------------------------------------
    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            self._paint(p)
        except Exception as e:  # noqa: BLE001
            errlog.report(e, "ChartWidget.paint")
        finally:
            p.end()

    def _message(self, p: QPainter, text: str) -> None:
        p.setPen(QPen(QColor(theme.MUTED)))
        p.drawText(QRectF(self.rect()), _CENTER, text)

    def _paint(self, p: QPainter) -> None:
        self._hit = []
        font = QFont(self.font())
        font.setPixelSize(11)
        p.setFont(font)
        if self.loading:
            return self._message(p, "Загрузка…")
        if not self.series:
            return self._message(p, self.empty_text)

        names = sorted(self.series, key=str.lower)
        fm = p.fontMetrics()
        # легенда (если рядов больше одного)
        legend_h = 0
        if len(names) > 1:
            x, y = 8.0, 6.0
            for n in names:
                label = fm.elidedText(n, Qt.TextElideMode.ElideRight, 170)
                w = fm.horizontalAdvance(label) + 26
                if x + w > self.width() - 8:
                    x, y = 8.0, y + 16
                p.setBrush(QBrush(QColor(self.color_of(n))))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QPointF(x + 4, y + 7), 4, 4)
                p.setPen(QPen(QColor(theme.MUTED)))
                p.drawText(QRectF(x + 14, y, w, 14), _LEFT, label)
                x += w + 6
            legend_h = y + 18

        all_vals = [v for s in self.series.values() for _, v in s]
        lo, hi = chartmath.value_range(all_vals, floor_zero=self.floor_zero,
                                       fixed=self.fixed_range)
        yt = chartmath.nice_ticks(lo, hi, 4)
        if self.fixed_range is None and yt:
            lo, hi = min(lo, yt[0]), max(hi, yt[-1])
        label_w = max((fm.horizontalAdvance(chartmath.fmt_value(t)) for t in yt), default=20) + 10
        plot = QRectF(label_w + 6, max(10.0, legend_h), self.width() - label_w - 20,
                      self.height() - max(10.0, legend_h) - 26)
        if plot.width() < 40 or plot.height() < 40:
            return
        span_y = (hi - lo) or 1.0

        def py(v: float) -> float:
            return plot.bottom() - (v - lo) / span_y * plot.height()

        # сетка и подписи Y
        for t in yt:
            y = py(t)
            if y < plot.top() - 1 or y > plot.bottom() + 1:
                continue
            p.setPen(QPen(QColor("#2a2a2a"), 1))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            p.setPen(QPen(QColor(theme.MUTED)))
            p.drawText(QRectF(0, y - 8, label_w, 16), _RIGHT, chartmath.fmt_value(t))

        # ось X
        stamps = sorted({t for s in self.series.values() for t, _ in s})
        t0, t1 = stamps[0], stamps[-1]
        if self.kind == "bars":
            slot_of = {t: i for i, t in enumerate(stamps)}
            n = len(stamps)

            def px(t: float) -> float:
                return plot.left() + (slot_of[t] + 0.5) / n * plot.width()
        else:
            if t1 == t0:
                t0, t1 = t0 - 1800, t1 + 1800

            def px(t: float) -> float:
                return plot.left() + 12 + (t - t0) / (t1 - t0) * (plot.width() - 24)

        span = stamps[-1] - stamps[0]
        want = max(2, int(plot.width() // 90))
        if self.kind == "bars":
            step = max(1, len(stamps) // want)
            tick_ts = stamps[::step]
        else:
            tick_ts = [t0 + (t1 - t0) * i / (want - 1) for i in range(want)]
        p.setPen(QPen(QColor(theme.MUTED)))
        for t in tick_ts:
            x = px(t)
            text = chartmath.fmt_time(t, span)
            p.drawText(QRectF(x - 40, plot.bottom() + 6, 80, 16), _TOP_CENTER, text)

        # ряды
        nser = len(names)
        for si, name in enumerate(names):
            col = QColor(self.color_of(name))
            pts = self.series[name]
            if self.kind == "bars":
                slot_w = plot.width() / len(stamps)
                bw = max(3.0, min(26.0, slot_w * 0.8 / nser))
                for t, v in pts:
                    cx = px(t) + (si - (nser - 1) / 2) * bw
                    y0, y1 = py(max(lo, min(0.0, hi))), py(v)
                    rect = QRectF(cx - bw / 2 + 0.5, min(y0, y1), bw - 1, max(1.5, abs(y0 - y1)))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QBrush(col))
                    p.drawRoundedRect(rect, 2, 2)
                    self._hit.append((cx, min(y0, y1), (name, t, v)))
                continue
            xy = [QPointF(px(t), py(v)) for t, v in pts]
            if self.kind == "line" and len(xy) > 1:
                p.setPen(QPen(col, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                              Qt.PenJoinStyle.RoundJoin))
                p.setBrush(Qt.BrushStyle.NoBrush)
                for a, b in zip(xy, xy[1:]):
                    p.drawLine(a, b)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(col))
            r = 3.5 if len(xy) < 60 else 2.5
            for q, (t, v) in zip(xy, pts):
                p.drawEllipse(q, r, r)
                self._hit.append((q.x(), q.y(), (name, t, v)))

        # подсказка
        if self._hover:
            hx, hy, (name, t, v) = self._hover
            p.setPen(QPen(QColor(theme.TEXT), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(hx, hy), 6, 6)
            lines = [name, chartmath.fmt_value(v, self.unit), chartmath.fmt_full_time(t)]
            w = max(fm.horizontalAdvance(s) for s in lines) + 20
            h = 16 * len(lines) + 12
            bx = min(max(4.0, hx + 12), self.width() - w - 4)
            by = hy - h - 10 if hy - h - 10 > 2 else hy + 12
            p.setPen(QPen(QColor(theme.BORDER), 1))
            p.setBrush(QBrush(QColor("#111111")))
            p.drawRoundedRect(QRectF(bx, by, w, h), 8, 8)
            for i, s in enumerate(lines):
                p.setPen(QPen(QColor(self.color_of(name) if i == 1 else theme.TEXT
                                     if i == 0 else theme.MUTED)))
                p.drawText(QRectF(bx + 10, by + 6 + i * 16, w - 12, 16), _LEFT, s)


class TimelineWidget(QWidget):
    """Полоса активности: работа (лайм), простои (тёмный), период без данных (штриховка)."""

    session_clicked = Signal(int)

    COLORS = {None: theme.LIME, "manual_stop": theme.LIME, "windows_shutdown": theme.LIME,
              "unexpected": theme.CORAL, "unknown": theme.AMBER}

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setMinimumHeight(86)
        self.setMouseTracking(True)
        self.segs: list = []
        self.w0 = self.w1 = 0.0
        self.since = 0.0
        self._rects: list[tuple[QRectF, object]] = []
        self._hover = None
        self._tip_text = ""

    def set_data(self, segs, w0: float, w1: float, tracking_since: float) -> None:
        self.segs, self.w0, self.w1, self.since = segs, w0, w1, tracking_since
        self._hover = None
        self.update()

    def _bar(self) -> QRectF:
        return QRectF(8, 14, max(10.0, self.width() - 16), 34)

    def _x(self, t: float) -> float:
        bar = self._bar()
        return bar.left() + (t - self.w0) / max(1.0, self.w1 - self.w0) * bar.width()

    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        pos = ev.position()
        self._hover = next((s for r, s in self._rects if r.adjusted(-2, 0, 2, 0).contains(pos)), None)
        self.setCursor(Qt.CursorShape.PointingHandCursor if self._hover else Qt.CursorShape.ArrowCursor)
        self._pos = pos
        self.update()

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        if self._hover is not None and ev.button() == Qt.MouseButton.LeftButton:
            self.session_clicked.emit(int(self._hover.id))

    def leaveEvent(self, _ev) -> None:  # noqa: N802
        self._hover = None
        self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        from datetime import datetime
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            font = QFont(self.font())
            font.setPixelSize(11)
            p.setFont(font)
            bar = self._bar()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor("#2a2a2a")))
            p.drawRoundedRect(bar, 8, 8)
            if self.since > self.w0:                      # до начала учёта данных нет
                x1 = min(bar.right(), self._x(self.since))
                p.setBrush(QBrush(QColor("#161616"), Qt.BrushStyle.BDiagPattern))
                p.setPen(QPen(QColor("#2f2f2f"), 1))
                p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(0.0, x1 - bar.left()), bar.height()), 8, 8)
            self._rects = []
            for a, b, sess in self.segs:
                col = QColor(self.COLORS.get(sess.end_reason, theme.LIME))
                r = QRectF(self._x(a), bar.top(), max(2.0, self._x(b) - self._x(a)), bar.height())
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(col))
                p.drawRoundedRect(r, 5, 5)
                self._rects.append((r, sess))
            # ось
            span = self.w1 - self.w0
            n = 6
            p.setPen(QPen(QColor(theme.MUTED)))
            for i in range(n + 1):
                t = self.w0 + span * i / n
                x = self._x(t)
                fmt = "%H:%M" if span <= 36 * 3600 else "%d.%m"
                txt = datetime.fromtimestamp(t).strftime(fmt)
                p.drawText(QRectF(x - 30, bar.bottom() + 6, 60, 16), _TOP_CENTER, txt)
            if self._hover is not None:
                s = self._hover
                a = max(self.w0, s.start)
                b = min(self.w1, s.end if s.end is not None else self.w1)
                from ..core import chartmath, uptime
                lines = [
                    f"{datetime.fromtimestamp(s.start).strftime('%d.%m %H:%M')} — "
                    + (datetime.fromtimestamp(s.end).strftime('%d.%m %H:%M') if s.end else "сейчас"),
                    f"Длительность: {chartmath.fmt_duration((s.end or self.w1) - s.start)}",
                    s.strategy or "стратегия не определена",
                    uptime.END_TITLES.get(s.end_reason, ""),
                ]
                fm = p.fontMetrics()
                w = max(fm.horizontalAdvance(t) for t in lines) + 20
                h = 16 * len(lines) + 12
                x = min(max(4.0, self._pos.x() + 10), self.width() - w - 4)
                y = bar.bottom() + 24 if bar.bottom() + 24 + h < self.height() else max(2.0, bar.top() - h - 4)
                p.setPen(QPen(QColor(theme.BORDER), 1))
                p.setBrush(QBrush(QColor("#111111")))
                p.drawRoundedRect(QRectF(x, y, w, h), 8, 8)
                for i, t in enumerate(lines):
                    p.setPen(QPen(QColor(theme.TEXT if i == 0 else theme.MUTED)))
                    p.drawText(QRectF(x + 10, y + 6 + i * 16, w - 12, 16), _LEFT, t)
                del a, b
        except Exception as e:  # noqa: BLE001
            errlog.report(e, "TimelineWidget.paint")
        finally:
            p.end()
