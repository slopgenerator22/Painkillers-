from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QMenu, QScrollArea, QVBoxLayout, QWidget)

from ..core import strategy_meta as SM
from ..core import tester
from ..core.strategies import FILTERS, matches_filter, matches_query
from .context import AppContext
from .widgets import EditDialog, IconButton, PillButton, ask, make_label, notify

# служебные фильтры (ключи не пересекаются с подписями FILTERS)
F_FAV, F_CUSTOM, F_HIDDEN = "@fav", "@custom", "@hidden"


def _short(text: str, n: int = 80) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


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
        self.star = IconButton("star", 30)
        self.star.setChecked(ctx.meta.is_favorite(name))
        self.star.setToolTip("Избранное")
        self.star.clicked.connect(lambda: ctx.toggle_favorite(self.name))
        lay.addWidget(self.star, 0, Qt.AlignmentFlag.AlignVCenter)
        st = ctx.by_name.get(name)
        col = QVBoxLayout()
        col.setSpacing(0)
        trow = QHBoxLayout()
        trow.setSpacing(8)
        self.title = make_label(st.title if st else name, "h")
        trow.addWidget(self.title)
        if st is not None and st.custom:
            tag = make_label("свой", "small")
            tag.setStyleSheet("background:#2e2e2e;border-radius:9px;padding:1px 9px;")
            trow.addWidget(tag)
        trow.addStretch(1)
        self.note = make_label("", "small")
        col.addStretch(1)
        col.addLayout(trow)
        col.addWidget(self.note)
        col.addStretch(1)
        lay.addLayout(col, 1)
        self.ping = make_label("", "small")
        lay.addWidget(self.ping)
        self.button = PillButton("Запустить", "outline", 34)
        self.button.setMinimumWidth(112)
        self.button.clicked.connect(self._clicked)
        lay.addWidget(self.button)
        self.more = IconButton("dots", 30)
        self.more.setToolTip("Действия")
        self.more.clicked.connect(self._menu)
        lay.addWidget(self.more, 0, Qt.AlignmentFlag.AlignVCenter)

    def _menu(self) -> None:
        ctx = self.ctx
        st = ctx.by_name.get(self.name)
        if st is None:
            return
        m = QMenu(self)
        fav, hid = ctx.meta.is_favorite(self.name), ctx.meta.is_hidden(self.name)
        a_fav = m.addAction("Убрать из избранного" if fav else "В избранное")
        a_hide = m.addAction("Показать в списке" if hid else "Скрыть из списка")
        m.addSeparator()
        a_note = m.addAction("Заметка…")
        a_edit = a_del = None
        if st.custom:
            a_edit = m.addAction("Имя и описание…")
            a_del = m.addAction("Убрать из списка (файл останется)")
        chosen = m.exec(self.more.mapToGlobal(self.more.rect().bottomLeft()))
        if chosen is None:
            return
        if chosen is a_fav:
            ctx.toggle_favorite(self.name)
        elif chosen is a_hide:
            ctx.toggle_hidden(self.name)
        elif chosen is a_note:
            dlg = EditDialog(self, f"Заметка: {st.title}", "Текст заметки",
                             ctx.meta.note(self.name))
            if dlg.exec():
                ctx.set_strategy_note(self.name, dlg.values()[1])
        elif a_edit is not None and chosen is a_edit:
            dlg = EditDialog(self, "Своя стратегия", "Описание", st.description,
                             name_label="Отображаемое имя", name=st.display or "",
                             name_placeholder=st.name)
            if dlg.exec():
                name, desc = dlg.values()
                ctx.update_custom(st.custom_id or "", name, desc)
        elif a_del is not None and chosen is a_del:
            ctx.remove_custom(self.name)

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
        st = ctx.by_name.get(self.name)
        extra = ctx.meta.note(self.name) or (st.description if st else "")
        base = ctx.strategy_note(self.name)
        if st is not None and st.missing:
            base = "файл не найден: " + str(st.file)
        elif st is not None and st.custom and not base:
            base = _short(str(st.file), 60)
        text = f"{base} · {_short(extra)}" if extra and base else (base or _short(extra))
        self.note.setText(text)
        self.note.setToolTip(extra or "")
        p = ctx.strategy_ping(self.name)
        self.ping.setText(f"пинг {p:.0f} мс" if p is not None else "")
        self.button.setText("Запущена" if running else "Запустить")
        self.button.set_variant("primary" if running else "outline")
        self.button.setEnabled(not ctx.locked and not (st is not None and st.missing))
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
        self.b_add = PillButton("Добавить BAT", "outline", 42)
        self.b_add.setToolTip("Импорт своей стратегии из .bat-файла")
        self.b_add.clicked.connect(self._add_custom)
        head.addWidget(self.b_add, 0, Qt.AlignmentFlag.AlignVCenter)
        self.search = QLineEdit()
        self.search.setPlaceholderText("поиск по имени…")
        self.search.setFixedSize(220, 42)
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
        for label, key in (("Избранное", F_FAV), ("Свои", F_CUSTOM), ("Скрытые", F_HIDDEN)):
            self.pills[key] = self._pill(label, key)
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

    # --- список ---------------------------------------------------------
    def _signature(self) -> tuple:
        m = self.ctx.meta
        return tuple((s.name, s.title, s.custom, s.missing, s.description, m.is_favorite(s.name),
                      m.is_hidden(s.name), m.note(s.name)) for s in self.ctx.strategies)

    def _passes(self, s, key: str | None) -> bool:
        m = self.ctx.meta
        hidden = m.is_hidden(s.name)
        if key == F_HIDDEN:
            return hidden
        if hidden:
            return False
        if key == F_FAV:
            return m.is_favorite(s.name)
        if key == F_CUSTOM:
            return s.custom
        return matches_filter(s, key)

    def _build_rows(self) -> None:
        for row in self.rows.values():
            self.list_lay.removeWidget(row)
            row.deleteLater()
        self.rows = {}
        ctx = self.ctx
        ordered = sorted(ctx.strategies, key=lambda s: not ctx.meta.is_favorite(s.name))  # избранные сверху
        for s in ordered:
            row = StrategyRow(ctx, s.name)
            self.rows[s.name] = row
            self.list_lay.insertWidget(self.list_lay.count() - 2, row)
        self._sig = self._signature()
        counts = {None: sum(1 for s in ctx.strategies if self._passes(s, None)),
                  F_FAV: sum(1 for s in ctx.strategies if self._passes(s, F_FAV)),
                  F_CUSTOM: sum(1 for s in ctx.strategies if self._passes(s, F_CUSTOM)),
                  F_HIDDEN: sum(1 for s in ctx.strategies if self._passes(s, F_HIDDEN))}
        self.pill_all.setText(f"Все · {counts[None]}")
        for key, title in ((F_FAV, "Избранное"), (F_CUSTOM, "Свои"), (F_HIDDEN, "Скрытые")):
            self.pills[key].setText(f"{title} · {counts[key]}")
        # фильтры без единого совпадения остаются видимыми, но неактивными
        for label, _fn in FILTERS:
            n = sum(1 for s in ctx.strategies if self._passes(s, label))
            self.pills[label].setEnabled(n > 0)
            self.pills[label].setToolTip(f"Найдено: {n}")
        if self._filter in self.pills and not self.pills[self._filter].isEnabled() \
                and self._filter not in (None, F_FAV, F_CUSTOM, F_HIDDEN):
            self._filter = None
            self.pill_all.setChecked(True)
        self._apply_filter()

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
            vis = self._passes(s, self._filter) and matches_query(s, q)
            row.setVisible(vis)
            shown += vis
        texts = {F_FAV: "В избранном пока ничего нет. Нажмите ★ у стратегии.",
                 F_CUSTOM: "Своих стратегий нет. Нажмите «Добавить BAT».",
                 F_HIDDEN: "Скрытых стратегий нет."}
        self.empty.setText(texts.get(self._filter, "Ничего не найдено") if not q
                           else "Ничего не найдено")
        self.empty.setVisible(shown == 0)

    def refresh(self, *_args) -> None:
        if self._signature() != getattr(self, "_sig", None):
            self._build_rows()
        for row in self.rows.values():
            row.update_view()
        locked = self.ctx.locked
        self.b_tests.setEnabled(not locked and bool(self.ctx.found))
        self.b_install.setEnabled(not locked and bool(self.ctx.found))
        self.b_add.setEnabled(not locked)

    # --- импорт своих BAT ---------------------------------------------------
    def _add_custom(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Выберите BAT-файлы стратегий", "",
                                                "BAT-файлы (*.bat *.cmd)")
        added = 0
        for f in files:
            path = Path(f)
            v = SM.validate_bat(path)
            if not v.ok:
                notify(self, "Файл не подходит", f"{path.name}\n\n" + "\n".join(v.errors))
                continue
            text = (f"Имя: {path.stem}\nФайл: {path}\nРазмер: {v.size} Б, строк: {v.lines}\n\n")
            if v.warnings:
                text += ("Внимание: в файле есть команды, нетипичные для стратегий: "
                         + ", ".join(v.warnings) + ".\n\n")
            text += ("BAT-файл исполняется от имени администратора. Добавляйте только файлы из "
                     "надёжных источников. Файл не изменяется и не копируется, запускается он "
                     "только вручную, после отдельного подтверждения.\n\nДобавить в список?")
            if not ask(self, "Добавить стратегию", text, yes="Добавить"):
                continue
            try:
                self.ctx.import_custom(path)
                added += 1
            except SM.DuplicateError as e:
                notify(self, "Уже добавлено", str(e))
            except SM.MetaError as e:
                notify(self, "Не удалось добавить", str(e))
        if added:
            self.pills[F_CUSTOM].setChecked(True)
            self._set_filter(F_CUSTOM)

    def _run_all_tests(self) -> None:
        self.ctx.go_tab.emit(self.ctx.TAB_TESTS)
        self.ctx.run_tests(tester.STANDARD, None)
