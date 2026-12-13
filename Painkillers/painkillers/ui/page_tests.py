from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel, QProgressBar,
                               QScrollArea, QVBoxLayout, QWidget)

from ..core import tester
from .context import AppContext
from .widgets import PickDialog, PillButton, make_label, notify

_DESC = {
    tester.STANDARD: "Проверка доступности целей из utils\\targets.txt (HTTP, TLS 1.2/1.3, пинг) "
                     "для каждой стратегии. Занимает несколько минут.",
    tester.DPI: "DPI-чекеры: проверка обрыва соединения после передачи ~16 КБ "
                "(признак DPI-ограничения) для каждой стратегии.",
}


class ResultRow(QFrame):
    def __init__(self, name: str):
        super().__init__()
        self.setObjectName("row")
        self.setMinimumHeight(48)
        self.name = name
        self.ok = 0
        self.bad = 0
        self.ping: float | None = None
        self.final = False
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 6, 16, 6)
        lay.setSpacing(12)
        self.dot = QLabel()
        self.dot.setFixedSize(10, 10)
        lay.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignVCenter)
        self.title = make_label(name, "h")
        lay.addWidget(self.title, 1)
        self.stats = make_label("", "small")
        lay.addWidget(self.stats)
        self.set_state("running")

    def set_state(self, state: str, text: str = "") -> None:
        colors = {"running": "#9a9a9a", "ok": "#e6ff4d", "bad": "#ff8a7a", "failed": "#ff8a7a"}
        c = colors.get(state, "#9a9a9a")
        self.dot.setStyleSheet(f"background: {c}; border-radius: 5px;")
        if state == "running":
            self.stats.setText(text or "идёт…")
        elif text:
            self.stats.setText(text)


class TestsPage(QWidget):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.kind = tester.STANDARD
        self.selected: list[str] | None = None   # None — все стратегии
        self.rows: dict[str, ResultRow] = {}
        self.total = 0
        self.cur: ResultRow | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        head = QHBoxLayout()
        head.addWidget(make_label("Тесты", "title"))
        head.addStretch(1)
        self.kind_group = QButtonGroup(self)
        self.kind_group.setExclusive(True)
        self.b_std = PillButton("Стандартные", "filter", 34)
        self.b_dpi = PillButton("DPI-чекеры", "filter", 34)
        for b, k in ((self.b_std, tester.STANDARD), (self.b_dpi, tester.DPI)):
            b.setCheckable(True)
            self.kind_group.addButton(b)
            b.clicked.connect(lambda _=False, kk=k: self._set_kind(kk))
            head.addWidget(b)
        self.b_std.setChecked(True)
        root.addLayout(head)

        self.desc = make_label(_DESC[tester.STANDARD], "small", wrap=True)
        root.addWidget(self.desc)

        controls = QHBoxLayout()
        controls.setSpacing(10)
        self.b_start = PillButton("Начать тесты", "primary", 40)
        self.b_start.clicked.connect(self._start)
        self.b_pick = PillButton("Все стратегии", "outline", 40)
        self.b_pick.clicked.connect(self._pick)
        self.b_stop = PillButton("Остановить", "danger", 40)
        self.b_stop.clicked.connect(ctx.stop_tests)
        self.b_stop.setEnabled(False)
        controls.addWidget(self.b_start)
        controls.addWidget(self.b_pick)
        controls.addStretch(1)
        controls.addWidget(self.b_stop)
        root.addLayout(controls)

        self.progress = QProgressBar()
        self.progress.setFixedHeight(8)
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 100)
        root.addWidget(self.progress)
        self.status = make_label("Готово к запуску.", "small")
        root.addWidget(self.status)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        self.res_lay = QVBoxLayout(holder)
        self.res_lay.setContentsMargins(0, 0, 6, 0)
        self.res_lay.setSpacing(6)
        self.hint = make_label("Здесь появятся результаты по каждой стратегии.", "muted",
                               align=Qt.AlignmentFlag.AlignCenter)
        self.res_lay.addWidget(self.hint)
        self.res_lay.addStretch(1)
        self.scroll.setWidget(holder)
        root.addWidget(self.scroll, 1)

        best = QHBoxLayout()
        best.setSpacing(10)
        self.best_label = make_label("", "h", "lime")
        best.addWidget(self.best_label, 1)
        self.b_best_run = PillButton("Запустить лучшую", "lime", 40)
        self.b_best_run.clicked.connect(self._run_best)
        self.b_best_svc = PillButton("Установить как службу", "outline", 40)
        self.b_best_svc.clicked.connect(self._install_best)
        best.addWidget(self.b_best_run)
        best.addWidget(self.b_best_svc)
        root.addLayout(best)

        ctx.test_started.connect(self._on_started)
        ctx.test_event.connect(self._on_event)
        ctx.test_finished.connect(self._on_finished)
        ctx.lock_changed.connect(self.refresh)
        self.refresh()

    # ------------------------------------------------------------------ управление
    def _set_kind(self, kind: str) -> None:
        self.kind = kind
        self.desc.setText(_DESC[kind])

    def _pick(self) -> None:
        files = tester.script_config_files(self.ctx.paths)
        if not files:
            notify(self.window(), "Нет стратегий", "В папке запрета нет .bat-файлов для тестов.")
            return
        current = set(self.selected) if self.selected else set(files)
        dlg = PickDialog(self.window(), "Стратегии для тестов", files, current)
        if dlg.exec():
            chosen = dlg.checked()
            if not chosen or len(chosen) == len(files):
                self.selected = None
                self.b_pick.setText("Все стратегии")
            else:
                self.selected = chosen
                self.b_pick.setText(f"Выбрано: {len(chosen)}")

    def _start(self) -> None:
        self.ctx.run_tests(self.kind, self.selected)

    def _best_name(self) -> str | None:
        name = self.ctx.last_best
        if name and name in self.ctx.by_name:
            return name
        done = [r for r in self.rows.values() if r.final and r.ok > 0]
        if done:
            top = max(done, key=lambda r: (r.ok, -r.bad))
            return top.name if top.name in self.ctx.by_name else None
        return None

    def _run_best(self) -> None:
        name = self._best_name()
        if name:
            self.ctx.go_tab.emit(self.ctx.TAB_HOME)
            self.ctx.start_strategy(name)

    def _install_best(self) -> None:
        name = self._best_name()
        if name:
            self.ctx.install_service(name)

    # ------------------------------------------------------------------ события
    def _clear_rows(self) -> None:
        for r in self.rows.values():
            self.res_lay.removeWidget(r)
            r.deleteLater()
        self.rows.clear()
        self.cur = None

    def _row(self, name: str) -> ResultRow:
        key = name.removesuffix(".bat")
        row = self.rows.get(key)
        if row is None:
            row = ResultRow(key)
            self.rows[key] = row
            self.res_lay.insertWidget(self.res_lay.count() - 1, row)
            self.hint.hide()
        return row

    def _on_started(self, kind: str, total: int) -> None:
        self._clear_rows()
        self.total = total
        self.progress.setValue(0)
        self.status.setText("Запуск тестера…")
        self.hint.show()
        self.best_label.setText("")
        self.refresh()

    def _on_event(self, ev) -> None:
        d, k = ev.data, ev.kind
        if k == "header":
            self.cur = self._row(d["name"])
            self.total = d["total"] or self.total
            self.progress.setValue(int((d["index"] - 1) * 100 / max(1, self.total)))
            self.status.setText(f"[{d['index']}/{d['total']}] {d['name']}")
        elif k == "target" and self.cur is not None and not self.cur.final:
            for _name, res in d.get("tokens", []):
                if res == "OK":
                    self.cur.ok += 1
                elif res in ("ERROR", "SSL"):
                    self.cur.bad += 1
            if d.get("timeout"):
                self.cur.bad += 1
            self.cur.set_state("running", f"идёт… OK {self.cur.ok} · ошибок {self.cur.bad}")
        elif k == "failed" and self.cur is not None:
            self.cur.final = True
            self.cur.set_state("failed", "не запустилась")
        elif k == "dpi":
            self.status.setText(f"DPI: {d['label']} · {d['status']}")
        elif k == "analytics":
            row = self._row(d["name"])
            row.final = True
            row.ok, row.bad = d["ok"], d["bad"]
            res = (self.ctx.config.results() or {}).get(row.name) or {}
            row.ping = res.get("ping")
            word = "блок/ошибок" if d["kind"] == tester.DPI else "ошибок"
            text = f"OK {row.ok} · {word} {row.bad}"
            if row.ping is not None:
                text += f" · пинг {row.ping:.0f} мс"
            row.set_state("ok" if row.bad == 0 and row.ok > 0 else "bad", text)
        elif k == "best":
            self.best_label.setText(f"Лучшая: {d['name'].removesuffix('.bat')}")
        elif k == "error":
            self.status.setText(d.get("text", ""))

    def _on_finished(self, rc: int, cancelled: bool) -> None:
        self.progress.setValue(100 if not cancelled else self.progress.value())
        if cancelled:
            self.status.setText("Тесты остановлены.")
        elif rc != 0 and not self.rows:
            self.status.setText("Тесты не удались — подробности в журнале («Сервис»).")
        else:
            self.status.setText("Тесты завершены."
                                + (f" Отчёт: {self.ctx.last_report}" if self.ctx.last_report else ""))
        self._sort_rows()
        name = self._best_name()
        if name and not cancelled:
            self.best_label.setText(f"Лучшая: {name}")
        elif not name:
            self.best_label.setText("")
        self.cur = None
        self.refresh()

    def _sort_rows(self) -> None:
        ordered = sorted(self.rows.values(), key=lambda r: (not r.final or r.ok == 0, -r.ok, r.bad))
        for r in ordered:
            self.res_lay.removeWidget(r)
        for i, r in enumerate(ordered):
            self.res_lay.insertWidget(i, r)

    def refresh(self, *_args) -> None:
        ctx = self.ctx
        running = ctx.tests_running
        self.b_start.setEnabled(not ctx.locked)
        self.b_pick.setEnabled(not ctx.locked)
        self.b_std.setEnabled(not running)
        self.b_dpi.setEnabled(not running)
        self.b_stop.setEnabled(running)
        have_best = bool(self._best_name()) and not running
        self.b_best_run.setEnabled(have_best and not ctx.locked)
        self.b_best_svc.setEnabled(have_best and not ctx.locked)
