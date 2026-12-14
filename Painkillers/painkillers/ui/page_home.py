from __future__ import annotations

from collections import deque

from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QMenu, QVBoxLayout, QWidget

from ..core import settings_files as sf
from ..core.pulse import ping_tone, pulse_period
from .context import AppContext
from .widgets import (Card, Chip, MetricCard, PillButton, PowerButton, ToggleCard,
                      make_label, set_tone)


class HomePage(QWidget):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self._ping_hist: deque[float] = deque(maxlen=40)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        # --- заголовок + статус -------------------------------------------
        head = QHBoxLayout()
        head.addWidget(make_label("Painkillers", "title"))
        head.addStretch(1)
        self.status = Chip("", "off", 32)
        head.addWidget(self.status, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(head)

        # --- большая карточка: кнопка, стратегия, метрики -------------------
        big = Card()
        bl = QHBoxLayout(big)
        bl.setContentsMargins(20, 14, 20, 14)
        bl.setSpacing(22)
        self.power = PowerButton()
        self.power.clicked.connect(ctx.toggle_power)
        bl.addWidget(self.power, 0, Qt.AlignmentFlag.AlignVCenter)

        mid = QVBoxLayout()
        mid.setSpacing(4)
        mid.addStretch(1)
        mid.addWidget(make_label("СТРАТЕГИЯ", "caps"))
        self.name = make_label("—", "h")
        mid.addWidget(self.name)
        self.note = make_label("", "muted", wrap=True)
        mid.addWidget(self.note)
        self.change = PillButton("Сменить стратегию  ▾", "outline", 36)
        self.change.clicked.connect(self._pick_strategy)
        mid.addSpacing(4)
        mid.addWidget(self.change, 0, Qt.AlignmentFlag.AlignLeft)
        mid.addStretch(1)
        bl.addLayout(mid, 1)

        self.m_ping = MetricCard("Пинг средний", "lime", spark=True)
        self.m_err = MetricCard("Ошибки", "coral")
        self.m_err.setToolTip("Открыть журнал")
        self.m_err.clicked.connect(lambda: ctx.go_tab.emit(ctx.TAB_SERVICE))
        self.m_ping.set_clickable(False)
        bl.addWidget(self.m_ping)
        bl.addWidget(self.m_err)
        root.addWidget(big)

        # --- 2×2 переключатели ------------------------------------------------
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        self.t_game = ToggleCard("Game Filter", "игры и UDP")
        self.t_ipset = ToggleCard("IPSet Filter", "список ipset-all.txt")
        self.t_yt = ToggleCard("YouTube WS", "профиль для видео")
        self.t_auto = ToggleCard("Автозапуск", "служба Windows")
        grid.addWidget(self.t_game, 0, 0)
        grid.addWidget(self.t_ipset, 0, 1)
        grid.addWidget(self.t_yt, 1, 0)
        grid.addWidget(self.t_auto, 1, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        root.addLayout(grid)

        self.t_game.clicked.connect(self._game_menu)
        self.t_ipset.clicked.connect(ctx.cycle_ipset)
        self.t_yt.clicked.connect(self._yt_menu)
        self.t_auto.clicked.connect(self._auto_clicked)

        # --- нижние кнопки -------------------------------------------------------
        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        self.b_install = PillButton("Установить в автозапуск", "primary", 46)
        self.b_install.clicked.connect(lambda: ctx.install_service())
        self.b_update = PillButton("Проверить обновления", "outline", 46)
        self.b_update.clicked.connect(lambda: ctx.check_updates(manual=True))
        bottom.addWidget(self.b_install, 1)
        bottom.addWidget(self.b_update, 1)
        root.addLayout(bottom)
        root.addStretch(1)

        ctx.metrics_changed.connect(self._record_ping)  # раньше refresh: история уже свежая
        for sig in (ctx.status_changed, ctx.settings_changed, ctx.strategies_changed,
                    ctx.metrics_changed, ctx.lock_changed):
            sig.connect(self.refresh)
        self.refresh()

    def _record_ping(self, *_args) -> None:
        ctx = self.ctx
        if not ctx.is_active:
            self._ping_hist.clear()
        elif ctx.ping is not None:
            self._ping_hist.append(float(ctx.ping))

    # ------------------------------------------------------------------ меню
    def _menu(self) -> QMenu:
        m = QMenu(self)
        m.setCursor(Qt.CursorShape.PointingHandCursor)
        return m

    def _pick_strategy(self) -> None:
        ctx = self.ctx
        if not ctx.strategies:
            return
        m = self._menu()
        active = ctx.selected
        vis = ctx.visible_strategies()
        vis.sort(key=lambda s: (not ctx.meta.is_favorite(s.name),))   # избранные сверху
        for s in vis:
            a = m.addAction(("●  " if s.name == active else "    ")
                            + ("★ " if ctx.meta.is_favorite(s.name) else "") + s.title)
            a.triggered.connect(lambda _=False, n=s.name: ctx.select_strategy(n))
        m.exec(self.change.mapToGlobal(self.change.rect().bottomLeft()))

    def _game_menu(self) -> None:
        ctx = self.ctx
        m = self._menu()
        for mode in sf.GAME_MODES:
            a = m.addAction(("●  " if ctx.game.mode == mode else "    ")
                            + sf.GAME_MODE_TITLES[mode])
            a.triggered.connect(lambda _=False, md=mode: ctx.set_game_mode(md))
        m.exec(QCursor.pos())

    def _yt_menu(self) -> None:
        ctx = self.ctx
        m = self._menu()
        for name in ctx.info.ws_mode_names():
            title = "выключен" if name == "disabled" else name
            a = m.addAction(("●  " if ctx.ytws == name else "    ") + title)
            a.triggered.connect(lambda _=False, n=name: ctx.set_youtube_ws(n))
        m.exec(QCursor.pos())

    def _auto_clicked(self) -> None:
        if self.ctx.service_installed:
            self.ctx.remove_services()
        else:
            self.ctx.install_service()

    # ------------------------------------------------------------------ вид
    def refresh(self, *_args) -> None:
        ctx = self.ctx
        locked = ctx.locked
        active = ctx.is_active
        aname = ctx.active_name()

        if active:
            label = aname or "стратегия не определена"
            if ctx.status.service == "RUNNING":
                label += " (служба)"
            self.status.set_chip(f"●  работает · {label}", "on")
        else:
            self.status.set_chip("●  остановлено", "off")

        self.power.set_on(active)
        self.power.set_pulse(active, pulse_period(ctx.ping), ping_tone(ctx.ping))
        self.power.setEnabled(not locked and (bool(ctx.strategies) or active))
        shown = aname if active and aname else ctx.selected
        self.name.setText(shown or "стратегии не найдены")
        if ctx.status.service == "RUNNING":
            self.note.setText("Работает как служба Windows «zapret». Остановить её можно "
                              "в «Сервис» → «Удалить службы».")
        elif active:
            self.note.setText("Запущена вручную · сменить можно в «Стратегии»")
        elif ctx.selected:
            self.note.setText("Выбрана вручную · нажмите кнопку, чтобы запустить")
        else:
            self.note.setText("Положите Painkillers рядом с папкой запрета (general*.bat).")
        self.change.setEnabled(not locked and bool(ctx.strategies))

        tone = ping_tone(ctx.ping) if active else "lime"
        self.m_ping.set_value(f"{ctx.ping:.0f} мс" if active and ctx.ping is not None else "—")
        set_tone(self.m_ping.value, tone)
        self.m_ping.set_spark(list(self._ping_hist) if active else [], tone)
        self.m_err.set_value(str(ctx.errors) if active else "0")
        set_tone(self.m_err.value, "coral" if active and ctx.errors > 0 else "lime")

        g = ctx.game
        self.t_game.set_state("вкл" if g.enabled else "выкл", g.enabled,
                              "игры и UDP" if not g.enabled else sf.GAME_MODE_TITLES[g.mode])
        self.t_ipset.set_state(ctx.ipset, ctx.ipset == "loaded")
        yt_on = ctx.ytws != "disabled"
        self.t_yt.set_state("вкл" if yt_on else "выкл", yt_on,
                            ctx.ytws if yt_on else "профиль для видео")
        inst = ctx.service_installed
        self.t_auto.set_state("да" if inst else "нет", inst,
                              (ctx.status.service_strategy or "служба Windows") if inst
                              else "служба Windows")
        for t in (self.t_game, self.t_ipset, self.t_yt, self.t_auto):
            t.set_clickable(not locked)
        self.b_install.setEnabled(not locked and bool(ctx.strategies))
