"""Общее состояние приложения и все действия. Страницы только показывают данные и вызывают методы."""
from __future__ import annotations

import itertools
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QWidget

from ..core import constants as C
from ..core import diagnostics, installer, processes, tester, updates
from ..core import settings_files as sf
from ..core.batinfo import ServiceBatInfo
from ..core.config import Config
from ..core.paths import RepoPaths, user_data_dir
from ..core.probes import ProbeLoop, parse_targets
from ..core.strategies import Strategy, discover
from ..core.util import LogFn
from ..core.winproc import is_admin, reg_service_strategy, service_state
from .widgets import ask, notify


@dataclass
class Status:
    winws: list = field(default_factory=list)       # процессы winws2
    service: str | None = None                      # состояние службы zapret (None — нет)
    service_strategy: str | None = None             # стратегия, с которой установлена служба
    guess: str | None = None                        # имя стратегии по заголовку окна (запасной путь)


class _Poller(threading.Thread):
    """Раз в пару секунд опрашивает процессы и службу и отдаёт Status в GUI-поток."""

    def __init__(self, emit, config: Config):
        super().__init__(daemon=True, name="status-poller")
        self._emit = emit
        self._config = config
        self._stop_ev = threading.Event()
        self._wake = threading.Event()
        self._guess_cache: dict[int, str | None] = {}

    def poke(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        self._stop_ev.set()
        self._wake.set()

    def run(self) -> None:
        while not self._stop_ev.is_set():
            try:
                winws = processes.list_winws(("winws2.exe",))
                service = service_state(C.SERVICE_NAME)
                strat = reg_service_strategy() if service else None
                guess = None
                if winws and service != "RUNNING":
                    ls = self._config.get("last_start") or {}
                    known = any(ls.get("pid") == p.pid for p in winws)
                    if not known:
                        pid = winws[0].pid
                        if pid not in self._guess_cache:
                            self._guess_cache[pid] = processes.guess_strategy_name(pid)
                        guess = self._guess_cache[pid]
                self._emit(Status(winws, service, strat, guess))
            except Exception:  # noqa: BLE001 - опрос не должен падать
                pass
            self._wake.wait(2.0)
            self._wake.clear()


class AppContext(QObject):
    log_line = Signal(str, str)
    status_changed = Signal()
    settings_changed = Signal()
    strategies_changed = Signal()
    metrics_changed = Signal()
    lock_changed = Signal(bool)
    go_tab = Signal(int)
    update_found = Signal(str)
    test_started = Signal(str, int)
    test_event = Signal(object)
    test_finished = Signal(int, bool)

    _log_in = Signal(str, str)
    _status_in = Signal(object)
    _task_done = Signal(int, object, object)
    _test_in = Signal(object)
    _test_fin = Signal(int)

    TAB_HOME, TAB_STRATEGIES, TAB_SERVICE, TAB_TESTS = range(4)

    def __init__(self, paths: RepoPaths, config: Config):
        super().__init__()
        self.paths = paths
        self.config = config
        self.window: QWidget | None = None
        self.info = ServiceBatInfo.load(paths.service_bat, paths.version_txt)
        self.strategies: list[Strategy] = discover(paths.root)
        self.by_name = {s.name: s for s in self.strategies}
        sel = config.get("selected")
        default = "general" if "general" in self.by_name else (
            self.strategies[0].name if self.strategies else None)
        self.selected: str | None = sel if sel in self.by_name else default

        self.status = Status()
        self._first_status = True
        self.latest_remote: str | None = None

        # настройки (кэш)
        self.game = sf.GameFilter()
        self.ipset = "none"
        self.ytws = "disabled"
        self.auto_update = False

        # метрики
        self.ping: float | None = None
        self.errors = 0
        self.probe = ProbeLoop(parse_targets(paths.targets))

        # задачи и блокировка
        self._tokens = itertools.count(1)
        self._callbacks: dict[int, object] = {}
        self._busy = 0
        self.tests_running = False
        self._test_run: tester.TestRun | None = None
        self._test_kind = tester.STANDARD
        self._cur_test: str | None = None
        self._pings: dict[str, list[float]] = {}
        self.last_best: str | None = None
        self.last_report: str | None = None

        # журнал
        self.log_buffer: list[tuple[str, str, str]] = []
        self._log_path = user_data_dir() / "painkillers.log"
        self._rotate_log()

        self._log_in.connect(self._on_log_in)
        self._status_in.connect(self._on_status)
        self._task_done.connect(self._on_task_done)
        self._test_in.connect(self._on_test_event)
        self._test_fin.connect(self._on_test_fin)

        self._poller = _Poller(lambda st: self._status_in.emit(st), config)
        self._metrics_timer = QTimer(self)
        self._metrics_timer.setInterval(1000)
        self._metrics_timer.timeout.connect(self._on_metrics)

    # ------------------------------------------------------------------ запуск
    def bootstrap(self) -> None:
        for w in self.info.warnings:
            self.log("warn", w)
        if not self.strategies:
            self.log("error", "В папке запрета не найдено ни одного general*.bat.")
        self.reload_settings()
        self.probe.start()
        self._poller.start()
        self._metrics_timer.start()
        if self.auto_update:
            self.check_updates(manual=False)

    def shutdown(self) -> None:
        self._metrics_timer.stop()
        self._poller.stop()
        self.probe.stop()

    def startup_problems(self) -> list[str]:
        out = []
        if not is_admin():
            out.append("Painkillers запущен без прав администратора — запуск стратегий, служб "
                       "и тестов не будет работать. Закройте приложение и запустите его "
                       "«от имени администратора».")
        if not self.paths.winws2.is_file():
            out.append("Не найден bin\\winws2.exe. Вероятно, антивирус удалил файл или поместил "
                       "его в карантин. Добавьте папку с запретом в исключения антивируса и "
                       "распакуйте архив заново.")
        if not self.paths.windivert_sys_present():
            out.append("В папке bin нет WinDivert64.sys. Антивирусы часто относят WinDivert к "
                       "«потенциально опасным программам» (детект WinDivert / RiskTool) и "
                       "удаляют его. Добавьте папку запрета в исключения антивируса или "
                       "отключите детект PUA, затем распакуйте архив заново.")
        return out

    # ------------------------------------------------------------------ журнал
    def log(self, level: str, text: str) -> None:
        self._log_in.emit(level, text)

    @property
    def logger(self) -> LogFn:
        return self.log

    def _rotate_log(self) -> None:
        try:
            if self._log_path.exists() and self._log_path.stat().st_size > 1_000_000:
                self._log_path.replace(self._log_path.with_suffix(".old"))
        except OSError:
            pass

    def _on_log_in(self, level: str, text: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_buffer.append((stamp, level, text))
        if len(self.log_buffer) > 3000:
            del self.log_buffer[:500]
        try:
            with open(self._log_path, "a", encoding="utf-8") as f:
                f.write(f"{stamp} [{level}] {text}\n")
        except OSError:
            pass
        self.log_line.emit(level, text)

    # ------------------------------------------------------------------ задачи
    @property
    def locked(self) -> bool:
        return self._busy > 0 or self.tests_running

    def _emit_lock(self) -> None:
        self.lock_changed.emit(self.locked)

    def run_task(self, fn, done=None) -> None:
        """fn(log) выполняется в потоке; done(result, error) — в GUI-потоке."""
        self._spawn(fn, done, locking=True)

    def _spawn(self, fn, done, locking: bool) -> None:
        token = next(self._tokens)
        self._callbacks[token] = (done, locking)
        if locking:
            self._busy += 1
            self._emit_lock()

        def work() -> None:
            res, err = None, None
            try:
                res = fn(self.log)
            except Exception as e:  # noqa: BLE001
                err = e
                self.log("error", f"Внутренняя ошибка: {e!r}")
            self._task_done.emit(token, res, err)

        threading.Thread(target=work, daemon=True, name=f"task-{token}").start()

    def _on_task_done(self, token: int, res, err) -> None:
        cb, locking = self._callbacks.pop(token, (None, False))
        if locking:
            self._busy = max(0, self._busy - 1)
        try:
            if cb:
                cb(res, err)
        finally:
            if locking:
                self._emit_lock()

    def _poke(self) -> None:
        self._poller.poke()

    # ------------------------------------------------------------------ состояние
    def _on_status(self, st: Status) -> None:
        was_active = self.is_active
        self.status = st
        if self._first_status:
            self._first_status = False
            name = self.active_name()
            if name in self.by_name:
                self.selected = name
            if self.is_active:
                self.log("info", "Обнаружен работающий обход: "
                                 f"{name or 'стратегия не определена'}"
                                 f"{' (служба)' if st.service == 'RUNNING' else ''}.")
        if self.is_active != was_active:
            self.probe.set_active(self.is_active)
            if self.is_active:
                self.probe.reset()
        elif self._first_status is False and self.is_active and not was_active:
            self.probe.set_active(True)
        self.status_changed.emit()

    @property
    def is_active(self) -> bool:
        return bool(self.status.winws) or self.status.service == "RUNNING"

    @property
    def service_installed(self) -> bool:
        return self.status.service is not None

    def active_name(self) -> str | None:
        st = self.status
        if st.service == "RUNNING" and st.service_strategy:
            return st.service_strategy
        if st.winws:
            ls = self.config.get("last_start") or {}
            for p in st.winws:
                if ls.get("pid") == p.pid and abs(ls.get("ctime", 0) - p.create_time) < 3:
                    return ls.get("strategy")
            return st.guess
        return None

    def _on_metrics(self) -> None:
        avg, errs, _total = self.probe.snapshot()
        self.ping, self.errors = avg, errs
        self.metrics_changed.emit()

    # ------------------------------------------------------------------ настройки
    def reload_settings(self) -> None:
        self.game = sf.read_game_filter(self.paths)
        self.ipset = sf.ipset_status(self.paths)
        self.ytws = sf.read_youtube_ws(self.paths, self.info)
        self.auto_update = sf.auto_update_enabled(self.paths)
        self.settings_changed.emit()

    def _fs_error(self, e: Exception) -> None:
        self.log("error", f"Не удалось изменить настройку: {e}")
        notify(self.window, "Ошибка", f"Не удалось изменить файл настройки:\n{e}")

    def set_game_mode(self, mode: str) -> None:
        if self.locked or mode == self.game.mode:
            return
        try:
            sf.set_game_mode(self.paths, mode)
        except OSError as e:
            return self._fs_error(e)
        self.log("ok", f"Game Filter: {sf.GAME_MODE_TITLES[mode]}")
        self.reload_settings()
        self.offer_restart()

    def set_youtube_ws(self, mode: str) -> None:
        if self.locked or mode == self.ytws:
            return
        try:
            sf.write_youtube_ws(self.paths, mode)
        except OSError as e:
            return self._fs_error(e)
        self.log("ok", f"YouTube WS: {mode}")
        self.reload_settings()
        self.offer_restart()

    def cycle_ipset(self) -> None:
        if self.locked:
            return
        try:
            status, msg = sf.ipset_cycle(self.paths)
        except OSError as e:
            return self._fs_error(e)
        if status is None:
            self.log("error", msg)
            notify(self.window, "IPSet Filter", msg)
            return
        self.log("ok", msg)
        self.reload_settings()
        self.offer_restart()

    def toggle_auto_update(self) -> None:
        try:
            sf.set_auto_update(self.paths, not self.auto_update)
        except OSError as e:
            return self._fs_error(e)
        self.log("ok", f"Автопроверка обновлений: {'вкл' if not self.auto_update else 'выкл'}")
        self.reload_settings()

    def select_strategy(self, name: str) -> None:
        if name not in self.by_name or name == self.selected:
            return
        self.selected = name
        self.config.set("selected", name)
        self.strategies_changed.emit()
        self.status_changed.emit()
        if self.status.winws and self.status.service != "RUNNING" and not self.locked:
            self.start_strategy(name)  # переключение «на лету» = перезапуск с новой стратегией

    # ------------------------------------------------------------------ стратегии
    def toggle_power(self) -> None:
        if self.locked:
            return
        if self.status.service == "RUNNING":
            notify(self.window, "Работает служба",
                   "Обход запущен как служба Windows «zapret». Чтобы остановить его, "
                   "удалите службу: Сервис → «Удалить службы».")
            return
        if self.status.winws:
            self.stop_strategy()
        else:
            self.start_strategy()

    def start_strategy(self, name: str | None = None) -> None:
        if self.locked:
            return
        name = name or self.selected
        strategy = self.by_name.get(name or "")
        if not strategy:
            notify(self.window, "Нет стратегии", "Выберите стратегию в разделе «Стратегии».")
            return
        if self.selected != name:
            self.selected = name
        self.config.set("selected", name)
        self.strategies_changed.emit()

        def done(res, err):
            if res is not None and res.ok:
                self.config.set("last_start", {"strategy": name, "pid": res.pid,
                                               "ctime": res.create_time})
                self.probe.reset()
                self.probe.add_errors(res.script_errors)
            elif res is not None:
                notify(self.window, "Не удалось запустить стратегию", res.message)
            self._poke()
            self.strategies_changed.emit()

        self.run_task(lambda log: processes.start_strategy(self.paths, strategy, log), done)

    def stop_strategy(self) -> None:
        if self.locked:
            return

        def done(res, err):
            if res is False:
                notify(self.window, "Не удалось остановить",
                       "winws2.exe не завершился. Закройте его в диспетчере задач.")
            self._poke()
            self.strategies_changed.emit()

        self.run_task(lambda log: processes.stop_strategy(log), done)

    # ------------------------------------------------------------------ служба
    def install_service(self, name: str | None = None, confirm: bool = True) -> None:
        if self.locked:
            return
        name = name or self.selected
        strategy = self.by_name.get(name or "")
        if not strategy:
            notify(self.window, "Нет стратегии", "Выберите стратегию в разделе «Стратегии».")
            return
        if confirm:
            text = (f"Установить стратегию «{name}» в автозапуск?\n\n"
                    "Будет создана служба Windows «zapret» (запуск при старте системы).")
            if self.service_installed:
                text += "\nУже установленная служба будет заменена."
            if self.status.winws:
                text += "\nТекущая запущенная стратегия будет остановлена."
            if not ask(self.window, "Автозапуск", text, yes="Установить"):
                return

        def done(res, err):
            if res:
                self.config.set("selected", name)
                self.selected = name
            else:
                notify(self.window, "Не удалось установить службу",
                       "Подробности — в журнале (раздел «Сервис»).\n\n"
                       "Частые причины: нет прав администратора, антивирус удалил "
                       "WinDivert64.sys, не запущена служба Base Filtering Engine.")
            self._poke()
            self.strategies_changed.emit()

        self.run_task(
            lambda log: installer.install_service(self.paths, self.info, strategy.file, log), done)

    def remove_services(self) -> None:
        if self.locked:
            return
        if not ask(self.window, "Удаление служб",
                   "Будут остановлены и удалены служба «zapret» и служба WinDivert, "
                   "а процессы winws/winws2 завершены.\n\nПродолжить?", yes="Удалить"):
            return

        def done(res, err):
            self._poke()
            self.strategies_changed.emit()

        self.run_task(lambda log: installer.remove_services(log), done)

    def offer_restart(self) -> None:
        """После смены настройки, требующей перезапуска (как в service.bat)."""
        if not self.is_active:
            return
        if self.service_installed:
            what = "Переустановить службу, чтобы применить изменение?"
        else:
            what = "Перезапустить стратегию, чтобы применить изменение?"
        if ask(self.window, "Нужен перезапуск",
               f"Изменение вступит в силу после перезапуска.\n\n{what}", yes="Перезапустить"):
            self.restart_active()

    def restart_active(self) -> None:
        if self.service_installed:
            name = self.status.service_strategy
            if name in self.by_name:
                self.install_service(name, confirm=False)
            else:
                notify(self.window, "Переустановка службы",
                       "Не удалось определить стратегию службы. Установите её заново в «Стратегии».")
        elif self.status.winws:
            self.start_strategy(self.active_name() or self.selected)

    # ------------------------------------------------------------------ сервис
    def check_updates(self, manual: bool = True) -> None:
        def done(res, err):
            if res is None:
                return
            if res.newer:
                self.latest_remote = res.remote
                self.update_found.emit(res.remote)
                if manual and ask(self.window, "Доступно обновление",
                                  f"Доступна версия {res.remote} (установлена {res.local}).\n\n"
                                  "Открыть страницу загрузки?", yes="Открыть"):
                    updates.open_download_page(self.info)
            elif manual and res.ok:
                notify(self.window, "Обновления", f"Установлена последняя версия: {res.local}.")
            elif manual:
                notify(self.window, "Обновления",
                       "Не удалось проверить обновления (нет связи с GitHub). "
                       "Это не влияет на работу запрета.")

        self._run_light(lambda log: updates.check_updates(self.info, log), done)

    def _run_light(self, fn, done) -> None:
        """Фоновая задача без блокировки интерфейса (проверка обновлений)."""
        self._spawn(fn, done, locking=False)

    def update_hosts(self) -> None:
        if self.locked:
            return
        self.run_task(lambda log: updates.update_hosts(self.info, log))

    def update_ipset(self) -> None:
        if self.locked:
            return

        def done(res, err):
            self.reload_settings()
            if res:
                self.offer_restart()

        self.run_task(lambda log: updates.update_ipset(self.paths, self.info, log), done)

    def run_diagnostics(self) -> None:
        if self.locked:
            return

        def done(res, err):
            self._poke()
            if res is not None and res.conflicts:
                if ask(self.window, "Конфликтующие службы",
                       "Найдены службы других обходов: " + ", ".join(res.conflicts) +
                       ".\nОни мешают zapret. Удалить их?", yes="Удалить"):
                    self.run_task(lambda log: diagnostics.remove_conflicts(res.conflicts, log),
                                  lambda r, e: self._poke())

        self.run_task(lambda log: diagnostics.run_diagnostics(self.paths, log), done)

    def clear_discord_cache(self) -> None:
        if self.locked:
            return
        if not ask(self.window, "Кэш Discord",
                   "Discord (Stable, PTB, Canary, Development) будет закрыт, а папки Cache, "
                   "Code Cache и GPUCache очищены.\n\nПродолжить?", yes="Очистить"):
            return
        self.run_task(lambda log: diagnostics.clear_discord_cache(log))

    # ------------------------------------------------------------------ тесты
    def run_tests(self, kind: str, selected_files: list[str] | None) -> None:
        if self.locked:
            return
        text = ("Тесты займут несколько минут. Стратегии будут запускаться по очереди, "
                "а текущий обход — остановлен; после тестов скрипт вернёт запущенный ранее "
                "winws2.")
        if self.service_installed:
            text += ("\n\nДля тестов нужно удалить установленную службу «zapret» — "
                     "это требование самого тестера.")
        if not ask(self.window, "Запуск тестов", text, yes="Начать"):
            return
        if self.service_installed:
            self.run_task(lambda log: installer.remove_services(log),
                          lambda r, e: self._launch_tests(kind, selected_files))
        else:
            self._launch_tests(kind, selected_files)

    def _launch_tests(self, kind: str, selected_files: list[str] | None) -> None:
        self._test_kind = kind
        self.last_best = None
        self.last_report = None
        self._pings.clear()
        self._cur_test = None
        self.tests_running = True
        self._emit_lock()
        run = tester.TestRun(self.paths, kind, selected_files,
                             on_event=lambda ev: self._test_in.emit(ev), log=self.log)
        self._test_run = run
        total = len(selected_files) if selected_files else len(
            tester.script_config_files(self.paths))
        self.test_started.emit(kind, total)

        def work() -> None:
            try:
                rc = run.run()
            except Exception as e:  # noqa: BLE001
                self.log("error", f"Ошибка тестов: {e!r}")
                rc = -1
            self._test_fin.emit(rc)

        threading.Thread(target=work, daemon=True, name="tests").start()

    def stop_tests(self) -> None:
        if self._test_run and self.tests_running:
            self.log("warn", "Остановка тестов…")
            self._test_run.cancel()

    def _on_test_event(self, ev) -> None:
        d = ev.data
        k = ev.kind
        if k == "header":
            self._cur_test = d["name"]
            self._pings[self._cur_test] = []
        elif k == "target" and self._cur_test and d.get("ping") is not None:
            self._pings.setdefault(self._cur_test, []).append(float(d["ping"]))
        elif k == "failed" and self._cur_test:
            self.config.record_result(self._cur_test.removesuffix(".bat"), ok=0, bad=0,
                                      ping=None, kind=self._test_kind, started=False)
        elif k == "analytics":
            pings = self._pings.get(d["name"]) or []
            avg = sum(pings) / len(pings) if pings else None
            self.config.record_result(d["name"].removesuffix(".bat"), ok=d["ok"], bad=d["bad"],
                                      ping=avg, kind=d["kind"])
        elif k == "best":
            self.last_best = d["name"].removesuffix(".bat") or None
        elif k == "saved":
            self.last_report = d["path"]
        self.test_event.emit(ev)

    def _on_test_fin(self, rc: int) -> None:
        cancelled = bool(self._test_run and self._test_run._cancelled)  # noqa: SLF001
        self.tests_running = False
        self._emit_lock()
        self.test_finished.emit(rc, cancelled)
        self.strategies_changed.emit()
        self._poke()

    # ------------------------------------------------------------------ заметки к стратегиям
    def strategy_note(self, name: str) -> str:
        parts = []
        if self.active_name() == name and self.is_active:
            parts.append("текущая")
        elif self.selected == name:
            parts.append("выбрана")
        res = (self.config.results() or {}).get(name)
        if res:
            from ..core.util import relative_day_ru

            when = relative_day_ru(res["ts"])
            if not res.get("started", True):
                parts.append(f"не запустилась при тесте · {when}")
            else:
                parts.append(f"проверена {when} · OK {res.get('ok', 0)}")
        else:
            parts.append("без проверки")
        return " · ".join(parts)

    def strategy_ping(self, name: str) -> float | None:
        if self.active_name() == name and self.is_active and self.ping is not None:
            return self.ping
        res = (self.config.results() or {}).get(name)
        return res.get("ping") if res else None

    def footer_text(self) -> str:
        ver = self.info.version or "?"
        s = f"Версия запрета: v{ver} · Версия GUI: v{C.GUI_VERSION}"
        if self.latest_remote:
            s += f" · доступна v{self.latest_remote}"
        return s

    @staticmethod
    def now() -> float:
        return time.time()
