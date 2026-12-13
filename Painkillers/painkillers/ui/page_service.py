from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from .context import AppContext
from .widgets import Card, LogView, PillButton, make_label


class ServicePage(QWidget):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        root.addWidget(make_label("Сервис и диагностика", "title"))

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)

        # --- Hosts и списки ---------------------------------------------------
        c1, l1 = self._card("Hosts и списки")
        self.b_hosts = PillButton("Обновить файл hosts", "outline", 38)
        self.b_hosts.clicked.connect(ctx.update_hosts)
        self.b_ipset = PillButton("Обновить ipset-all.txt", "outline", 38)
        self.b_ipset.clicked.connect(ctx.update_ipset)
        l1.addWidget(self.b_hosts)
        l1.addWidget(self.b_ipset)

        # --- Диагностика ------------------------------------------------------------
        c2, l2 = self._card("Диагностика")
        self.b_diag = PillButton("Запустить диагностику", "outline", 38)
        self.b_diag.clicked.connect(ctx.run_diagnostics)
        self.b_cache = PillButton("Очистить кэш Discord", "outline", 38)
        self.b_cache.clicked.connect(ctx.clear_discord_cache)
        l2.addWidget(self.b_diag)
        l2.addWidget(self.b_cache)

        # --- Обновления --------------------------------------------------------------
        c3, l3 = self._card("Обновления")
        sub = QHBoxLayout()
        self.auto_label = make_label("Автопроверка: выкл", "small")
        sub.addWidget(self.auto_label, 1)
        self.b_auto = PillButton("Переключить", "chip", 26)
        self.b_auto.setToolTip("Включить или выключить автопроверку при запуске")
        self.b_auto.clicked.connect(ctx.toggle_auto_update)
        sub.addWidget(self.b_auto)
        l3.addLayout(sub)
        self.b_check = PillButton("Проверить сейчас", "outline", 38)
        self.b_check.clicked.connect(lambda: ctx.check_updates(manual=True))
        l3.addWidget(self.b_check)

        # --- Удаление -------------------------------------------------------------------
        c4, l4 = self._card("Удаление")
        l4.addWidget(make_label("Снять службы и WinDivert", "small"))
        self.b_remove = PillButton("Удалить службы", "danger", 38)
        self.b_remove.clicked.connect(ctx.remove_services)
        l4.addWidget(self.b_remove)

        grid.addWidget(c1, 0, 0)
        grid.addWidget(c2, 0, 1)
        grid.addWidget(c3, 1, 0)
        grid.addWidget(c4, 1, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        root.addLayout(grid)

        self.log = LogView()
        self.log.setMinimumHeight(90)
        self.log.fill(ctx.log_buffer)
        root.addWidget(self.log, 1)
        ctx.log_line.connect(self._on_log)

        ctx.settings_changed.connect(self.refresh)
        ctx.lock_changed.connect(self.refresh)
        ctx.status_changed.connect(self.refresh)
        self.refresh()

    def _card(self, title: str) -> tuple[Card, QVBoxLayout]:
        card = Card()
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 14, 18, 16)
        lay.setSpacing(8)
        lay.addWidget(make_label(title, "h"))
        return card, lay

    def _on_log(self, level: str, text: str) -> None:
        stamp = self.ctx.log_buffer[-1][0] if self.ctx.log_buffer else ""
        self.log.add(stamp, level, text)

    def refresh(self, *_args) -> None:
        ctx = self.ctx
        locked = ctx.locked
        self.auto_label.setText(f"Автопроверка: {'вкл' if ctx.auto_update else 'выкл'}")
        self.b_auto.set_variant("chip_on" if ctx.auto_update else "chip")
        for b in (self.b_hosts, self.b_ipset, self.b_diag, self.b_cache, self.b_remove):
            b.setEnabled(not locked)
