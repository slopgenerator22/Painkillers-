"""Страница «Статистика»: аптайм запрета, график активности и история сессий."""
from __future__ import annotations

import time
from datetime import datetime

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QGridLayout, QHBoxLayout, QHeaderView,
                               QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..core import chartmath, uptime
from .bg import run_bg
from .charts import ChartWidget, TimelineWidget
from .context import AppContext
from .widgets import Card, PillButton, ask, make_label

_PERIODS = [("24h", "24 часа"), ("7d", "7 дней"), ("30d", "30 дней")]
_REASON_COLORS = {uptime.UNEXPECTED: "#ff8a7a", uptime.UNKNOWN: "#ffc46b",
                  uptime.START_FAILURE: "#ff8a7a", None: "#e6ff4d"}


def _fmt(ts: float | None) -> str:
    return "—" if ts is None else datetime.fromtimestamp(ts).strftime("%d.%m.%Y %H:%M:%S")


def _clock(sec: float) -> str:
    sec = int(sec)
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    m, s = divmod(r, 60)
    return (f"{d} д " if d else "") + f"{h:02d}:{m:02d}:{s:02d}"


def session_text(s: uptime.Session, now: float) -> str:
    lines = [
        f"Запуск: {_fmt(s.start)} ({uptime.START_TITLES.get(s.start_kind, s.start_kind)})",
        f"Остановка: {_fmt(s.end) if s.end else 'ещё работает'}",
        f"Длительность: {chartmath.fmt_duration(s.duration(now)) if s.end_reason != uptime.START_FAILURE else '—'}",
        f"Стратегия: {s.strategy or 'не определена'}",
        f"Режим: {'служба' if s.mode == 'service' else 'процесс'}",
        f"Итог: {uptime.END_TITLES.get(s.end_reason, s.end_reason)}",
    ]
    if s.message:
        lines.append(f"Сообщение: {s.message}")
    if s.end_reason == uptime.UNKNOWN:
        lines.append("Конец сессии — последнее подтверждённое время работы: Painkillers не видел "
                     "саму остановку (приложение было закрыто, сбой или перезагрузка).")
    return "\n".join(lines)


class StatsPage(QWidget):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.period = "24h"
        self._sessions: list[uptime.Session] = []
        self._gen = 0

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(make_label("Статистика", "title"))
        head.addStretch(1)
        self.pbtn: dict[str, PillButton] = {}
        for key, title in _PERIODS:
            b = PillButton(title, "filter", 34)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=key: self._set_period(k))
            self.pbtn[key] = b
            head.addWidget(b)
        self.pbtn[self.period].setChecked(True)
        outer.addLayout(head)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(0, 0, 6, 0)
        lay.setSpacing(10)
        scroll.setWidget(holder)
        outer.addWidget(scroll, 1)

        big = Card()
        bl = QVBoxLayout(big)
        bl.setContentsMargins(22, 14, 22, 14)
        bl.setSpacing(2)
        self.big = make_label("—", "title")
        self.big.setStyleSheet("font-size: 44px;")
        self.big_sub = make_label("", "small", wrap=True)
        bl.addWidget(make_label("Непрерывная работа запрета", "small"))
        bl.addWidget(self.big)
        bl.addWidget(self.big_sub)
        lay.addWidget(big)

        grid = QGridLayout()
        grid.setSpacing(10)
        self.vals: dict[str, tuple] = {}
        keys = [("24h", "За 24 часа"), ("7d", "За 7 дней"), ("30d", "За 30 дней"),
                ("startups", "Запусков"), ("shutdowns", "Остановок"), ("unexpected", "Непредвиденных"),
                ("longest", "Самая долгая"), ("average", "Средняя"), ("start_failures", "Сбоев запуска")]
        for i, (k, title) in enumerate(keys):
            card = Card(object_name="metric")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(16, 10, 16, 10)
            cl.setSpacing(0)
            v = make_label("—", "h")
            cl.addWidget(v)
            cl.addWidget(make_label(title, "small"))
            grid.addWidget(card, i // 3, i % 3)
            self.vals[k] = (v,)
        lay.addLayout(grid)

        self.note = make_label("", "small", wrap=True)
        lay.addWidget(self.note)

        chart_card = Card()
        cl = QVBoxLayout(chart_card)
        cl.setContentsMargins(14, 12, 14, 12)
        cl.addWidget(make_label("Активность (лайм — работает, коралл — непредвиденно, "
                                "янтарь — причина неизвестна, штриховка — нет данных)", "small", wrap=True))
        self.timeline = TimelineWidget()
        self.timeline.session_clicked.connect(self._show_session)
        cl.addWidget(self.timeline)
        self.bars = ChartWidget()
        self.bars.setMinimumHeight(170)
        cl.addWidget(self.bars)
        lay.addWidget(chart_card)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Запуск", "Остановка", "Длительность", "Стратегия",
                                              "Статус", "Причина"])
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setMinimumHeight(260)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hh.setStretchLastSection(True)
        self.table.itemDoubleClicked.connect(lambda it: self._show_session(
            int(self.table.item(it.row(), 0).data(Qt.ItemDataRole.UserRole))))
        lay.addWidget(self.table)
        foot = QHBoxLayout()
        foot.addWidget(make_label("Двойной щелчок по строке или клик по полосе — подробности.", "small"), 1)
        self.b_clear = PillButton("Очистить историю сессий", "danger", 34)
        self.b_clear.clicked.connect(self._clear)
        foot.addWidget(self.b_clear)
        lay.addLayout(foot)

        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._tick)

    # --- видимость: обновляем только на экране ---------------------------------
    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        self.reload()
        self.timer.start()

    def hideEvent(self, ev) -> None:  # noqa: N802
        self.timer.stop()
        super().hideEvent(ev)

    def _tick(self) -> None:
        self._gen_tick = getattr(self, "_gen_tick", 0) + 1
        now = time.time()
        cur = next((s for s in self._sessions if s.end is None and s.counted), None)
        self.big.setText(_clock(cur.duration(now)) if cur else "—")
        if self._gen_tick % 15 == 0:
            self.reload()

    def _set_period(self, key: str) -> None:
        self.period = key
        for k, b in self.pbtn.items():
            b.setChecked(k == key)
        self._render()

    # --- данные --------------------------------------------------------------------
    def reload(self) -> None:
        self._gen += 1
        gen = self._gen
        db, tr = self.ctx.sessions_db, self.ctx.uptime
        run_bg(self, lambda: (db.sessions(), tr.tracking_since),
               lambda res, err, g=gen: self._loaded(g, res, err))

    def _loaded(self, gen: int, res, err) -> None:
        if gen != self._gen:
            return
        if err is not None or res is None:
            self.note.setText(f"Не удалось прочитать статистику: {err}")
            return
        self._sessions, self._since = res
        self._render()

    def _render(self) -> None:
        now = time.time()
        sess, since = self._sessions, getattr(self, "_since", now)
        st = uptime.compute_stats(sess, now, since)
        cur = next((s for s in sess if s.end is None and s.counted), None)
        self.big.setText(_clock(cur.duration(now)) if cur else "—")
        if cur:
            self.big_sub.setText(f"Работает · {cur.strategy or 'стратегия не определена'} · "
                                 f"с {_fmt(cur.start)}")
        else:
            last = next((s for s in sess if s.counted and s.end), None)
            self.big_sub.setText("Запрет сейчас не работает" + (
                f" · последняя остановка {_fmt(last.end)} ({uptime.END_TITLES.get(last.end_reason)})"
                if last else "") + ("" if sess else ". Сессий пока нет."))
        for k in ("24h", "7d", "30d"):
            span = uptime.PERIOD_SECONDS[k]
            if st["covered"][k]:
                pct = st[k] / span * 100
                txt = f"{chartmath.fmt_duration(st[k])} · {pct:.0f}%"
            else:
                txt = chartmath.fmt_duration(st[k]) + " *"
            self.vals[k][0].setText(txt)
        for k in ("startups", "shutdowns", "unexpected", "start_failures"):
            self.vals[k][0].setText(str(st[k]))
        self.vals["longest"][0].setText(chartmath.fmt_duration(st["longest"]))
        self.vals["average"][0].setText(chartmath.fmt_duration(st["average"]))
        uncovered = [k for k, v in st["covered"].items() if not v]
        self.note.setText(f"Учёт ведётся с {_fmt(since)}; значения со * охватывают только это время. "
                          "«Самая долгая» и «Средняя» учитывают текущую сессию."
                          if uncovered else f"Учёт ведётся с {_fmt(since)}.")
        w1 = now
        w0 = now - uptime.PERIOD_SECONDS[self.period]
        self.timeline.set_data(uptime.segments(sess, self.period, now), w0, w1, since)
        b = uptime.buckets(sess, self.period, now, since)
        unit_name = "Часов работы"
        self.bars.set_data({unit_name: b}, kind="bars", unit=" ч", floor_zero=True,
                           fixed_range=(0.0, 1.0) if self.period == "24h" else (0.0, 24.0),
                           empty_text="Данных пока нет: учёт начался недавно.")
        self._fill_table(sess, now)

    def _fill_table(self, sess, now: float) -> None:
        self.table.setRowCount(len(sess))
        for i, s in enumerate(sess):
            dur = "—" if s.end_reason == uptime.START_FAILURE else chartmath.fmt_duration(s.duration(now))
            status = ("сбой запуска" if s.end_reason == uptime.START_FAILURE
                      else "работает" if s.end is None else "завершена")
            cells = [_fmt(s.start), _fmt(s.end) if s.end else "—", dur,
                     s.strategy or "—", status, uptime.END_TITLES.get(s.end_reason, "")
                     if s.end else uptime.START_TITLES.get(s.start_kind, "")]
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if c == 0:
                    it.setData(Qt.ItemDataRole.UserRole, s.id)
                if c in (4, 5):
                    it.setForeground(QColor(_REASON_COLORS.get(s.end_reason, "#f2f2f2")))
                self.table.setItem(i, c, it)
            self.table.setRowHeight(i, 36)

    def _show_session(self, sid: int) -> None:
        s = self.ctx.sessions_db.get(sid)
        if s is not None:
            from .widgets import notify
            notify(self, "Сессия", session_text(s, time.time()))

    def _clear(self) -> None:
        if not ask(self, "Очистить историю сессий",
                   "Удалить все завершённые сессии? Текущая сессия сохранится.\n"
                   "Действие нельзя отменить.", "Очистить"):
            return
        self.ctx.sessions_db.clear()
        self.reload()
