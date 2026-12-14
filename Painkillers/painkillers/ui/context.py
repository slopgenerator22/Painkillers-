"""Общее состояние приложения и все действия. Страницы только показывают данные и вызывают методы."""
from __future__ import annotations

import itertools
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QWidget

from ..core import constants as C
from ..core import diagnostics, errlog, installer, notifications, processes, tester, updates, uptime
from ..core.health import HealthMonitor
from ..core import settings_files as sf
from ..core.batinfo import ServiceBatInfo
from ..core.config import Config
from ..core.constants import APP_REPO, GUI_VERSION
from ..core.history import HistoryDB
from ..core.paths import RepoPaths, user_data_dir
from ..core.probes import ProbeLoop, parse_targets
from ..core.runrecorder import RunRecorder
from ..core.strategies import Strategy, discover, with_customs
from ..core.strategy_meta import (DuplicateError, MetaError, StrategyMeta, file_sha256, _norm)
from ..core.util import LogFn
from ..core.winproc import is_admin, reg_service_strategy, service_state
from .widgets import ask, notify


@dataclass
class Status:
    winws: list = field(default_factory=list)       # процессы winws2
    service: str | None = None                      # состояние службы zapret (None — нет)
    service_strategy: str | None = None             # стратегия, с которой установлена служба
    guess: str | None = None                        # имя стратегии по заголовку окна (запасной путь)


def _boot_time() -> float | None:
    try:
        import psutil
        return float(psutil.boot_time())
    except Exception:  # noqa: BLE001
        return None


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
    history_changed = Signal()

    _log_in = Signal(str, str)
    _status_in = Signal(object)
    _task_done = Signal(int, object, object)
    _test_in = Signal(object)
    _test_fin = Signal(int)

    TAB_HOME, TAB_STRATEGIES, TAB_SERVICE, TAB_TESTS, TAB_HISTORY, TAB_STATS = range(6)

    def __init__(self, paths: RepoPaths, config: Config):
        super().__init__()
        self.paths = paths
        self.config = config
        self.window: QWidget | None = None
        self.info = ServiceBatInfo.load(paths.service_bat, paths.version_txt)
        self.meta = StrategyMeta(user_data_dir() / "strategies.json")
        self.found: list[Strategy] = discover(paths.root)
        self.strategies: list[Strategy] = with_customs(self.found, self.meta.customs())
        self.by_name = {s.name: s for s in self.strategies}
        sel = config.get("selected")
        default = "general" if "general" in self.by_name else (
            self.strategies[0].name if self.strategies else None)
        self.selected: str | None = sel if sel in self.by_name else default

        self._pending_logs: list[tuple[str, str]] = []
        self.status = Status()
        self._first_status = True
        self.latest_remote: str | None = None
        self.latest_app: str | None = None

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

        # история тестов (SQLite) и запись текущего прогона
        self.history = self._open_history()
        self._recorder: RunRecorder | None = None
        self.last_run_summary: dict | None = None

        # учёт времени работы запрета (сессии)
        self.sessions_db = self._open_sessions()
        self.uptime = uptime.SessionTracker(self.sessions_db, boot_time=_boot_time())

        # уведомления Windows и мониторинг связи
        self.notifier = notifications.Notifier(
            self.notify_settings,
            on_unsupported=lambda text: self.log("warn", text))
        self.health = HealthMonitor(self.notify_settings().get("sensitivity", "normal"))
        self._health_lock = threading.Lock()
        self.probe.on_batch = self._on_probe_batch
        self._last_task_end = 0.0
        self._was_active: bool | None = None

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

    # ------------------------------------------------------------------ избранное, скрытые, свои
    def visible_strategies(self) -> list[Strategy]:
        return [s for s in self.strategies if not self.meta.is_hidden(s.name)]

    def reload_strategies(self) -> None:
        """Пересобирает список (динамический поиск general*.bat + импортированные)."""
        self.found = discover(self.paths.root)
        self.strategies = with_customs(self.found, self.meta.customs())
        self.by_name = {s.name: s for s in self.strategies}
        if self.selected not in self.by_name:
            vis = self.visible_strategies() or self.strategies
            self.selected = vis[0].name if vis else None
        self.strategies_changed.emit()

    def _meta_call(self, fn, *args) -> bool:
        try:
            fn(*args)
        except MetaError as e:
            notify(self.window, "Стратегии", str(e))
            return False
        self.reload_strategies()
        return True

    def toggle_favorite(self, name: str) -> None:
        self._meta_call(self.meta.set_favorite, name, not self.meta.is_favorite(name))

    def toggle_hidden(self, name: str) -> None:
        self._meta_call(self.meta.set_hidden, name, not self.meta.is_hidden(name))

    def set_strategy_note(self, name: str, text: str) -> None:
        self._meta_call(self.meta.set_note, name, text)

    def import_custom(self, path: Path, display: str = "") -> dict | None:
        """Добавляет BAT в список (без запуска). Исключения MetaError показывает вызывающий."""
        known = {_norm(s.file) for s in self.found}
        entry = self.meta.add_custom(path, taken_names={s.name for s in self.found},
                                     known_paths=known, display=display)
        self.log("ok", f"Добавлена своя стратегия: {entry['display'] or entry['name']} ({path})")
        self.reload_strategies()
        return entry

    def update_custom(self, cid: str, display: str, description: str) -> None:
        self._meta_call(lambda: self.meta.update_custom(cid, display=display,
                                                        description=description))

    def remove_custom(self, name: str) -> None:
        st = self.by_name.get(name)
        if not st or not st.custom or not st.custom_id:
            return
        if self.is_active and self.active_name() == name:
            notify(self.window, "Стратегии", "Сначала остановите эту стратегию.")
            return
        if not ask(self.window, "Удалить из списка",
                   f"Убрать «{st.title}» из списка стратегий?\n\nСам BAT-файл на диске "
                   "не удаляется. История тестов сохраняется.", yes="Убрать"):
            return
        self.meta.remove_custom(st.custom_id)
        self.log("info", f"Своя стратегия убрана из списка: {st.title}")
        self.reload_strategies()

    def _confirm_custom_launch(self, st: Strategy) -> bool:
        """Предупреждение перед запуском чужого BAT; подтверждение запоминается по хешу файла."""
        if st.missing or not st.file.is_file():
            notify(self.window, "Файл не найден", f"Файл стратегии пропал:\n{st.file}")
            return False
        try:
            sha = file_sha256(st.file)
        except OSError as e:
            notify(self.window, "Файл недоступен", str(e))
            return False
        if self.meta.is_trusted(st.custom_id or "", sha):
            return True
        changed = bool(self.meta.data["trusted"].get(st.custom_id or ""))
        why = ("Содержимое файла изменилось с момента последнего подтверждения.\n\n"
               if changed else "")
        if not ask(self.window, "Запуск своей стратегии",
                   f"{why}«{st.title}» — это BAT-файл, он выполняет команды от имени администратора.\n"
                   f"{st.file}\n\nЗапускайте только файлы из надёжных источников. Запустить?",
                   yes="Запустить"):
            return False
        try:
            self.meta.trust(st.custom_id or "", sha)
        except MetaError:
            pass
        return True

    # ------------------------------------------------------------------ уведомления
    def notify_settings(self) -> dict:
        return notifications.load_settings(self.config.get("notifications"))

    def set_notify_setting(self, key: str, value) -> None:
        s = self.notify_settings()
        if key in s and type(s[key]) is type(value):
            s[key] = value
            self.config.set("notifications", s)
            if key == "sensitivity":
                with self._health_lock:
                    self.health.set_sensitivity(value)
            self.settings_changed.emit()

    def toast(self, category: str, key: str, title: str, body: str = "",
              cooldown: float = 300.0) -> None:
        try:
            self.notifier.notify(category, key, title, body, cooldown)
        except Exception as e:  # noqa: BLE001
            errlog.report(e, "notify")

    def expected_change(self) -> bool:
        """True, если состояние запрета меняется по команде пользователя (идёт задача/только что закончилась)."""
        return self._busy > 0 or self.tests_running or time.time() - self._last_task_end < 8.0

    def _on_probe_batch(self, batch) -> None:
        """Из потока проб: ищем устойчивые проблемы связи и показываем уведомления."""
        if not self.is_active:
            return
        with self._health_lock:
            events = self.health.feed(batch, time.time())
        for ev in events:
            if ev.kind == "degraded":
                self.toast(notifications.MONITORING, "mon:degraded", "Связь ухудшилась",
                           f"Устойчивое ухудшение соединения: {ev.detail}.", 600)
                self.log("warn", f"Мониторинг: устойчивое ухудшение связи ({ev.detail}).")
            elif ev.kind == "service_down":
                self.toast(notifications.MONITORING, f"mon:down:{ev.key}", f"Недоступен: {ev.key}",
                           ev.detail, 900)
                self.log("warn", f"Мониторинг: {ev.detail}.")
            elif ev.kind == "repeated":
                self.toast(notifications.MONITORING, "mon:repeated", "Повторяющиеся проблемы со связью",
                           f"{ev.detail}.", 1800)
            elif ev.kind == "restored":
                self.toast(notifications.MONITORING, "mon:restored", "Связь восстановлена",
                           "Проверки снова проходят нормально.", 120)
                self.log("ok", "Мониторинг: связь восстановлена.")

    def _check_versions(self) -> None:
        """Сообщает об успешном обновлении (версия изменилась с прошлого запуска) и ищет новый Painkillers."""
        prev = self.config.get("seen_versions") or {}
        now = {"zapret": self.info.version or "", "painkillers": GUI_VERSION}
        if isinstance(prev, dict):
            if prev.get("zapret") and now["zapret"] and prev["zapret"] != now["zapret"]:
                self.toast(notifications.UPDATES, "upd:done:zapret", "Запрет обновлён",
                           f"Установлена версия {now['zapret']} (была {prev['zapret']}).", 3600)
            if prev.get("painkillers") and prev["painkillers"] != now["painkillers"]:
                self.toast(notifications.UPDATES, "upd:done:pk", "Painkillers обновлён",
                           f"Установлена версия {now['painkillers']} (была {prev['painkillers']}).", 3600)
        if prev != now:
            self.config.set("seen_versions", now)

        def done(res, err):
            if res:
                self.latest_app = res
                self.toast(notifications.UPDATES, f"upd:pk:{res}", "Новая версия Painkillers",
                           f"Доступна версия {res} (установлена {GUI_VERSION}).", 86400)
                self.log("info", f"Доступна новая версия Painkillers: {res}.")

        self._run_light(lambda log: updates.check_app_update(APP_REPO, GUI_VERSION, log), done)

    def _open_sessions(self) -> uptime.SessionDB:
        try:
            db = uptime.SessionDB(user_data_dir() / "sessions.sqlite3")
        except Exception as e:  # noqa: BLE001
            errlog.report(e, "SessionDB")
            db = uptime.SessionDB(Path(":memory:"))
        if db.recovered_from is not None:
            self._pending_logs.append(
                ("warn", f"Файл статистики работы был повреждён и сохранён как {db.recovered_from.name}."))
        return db

    def on_windows_shutdown(self) -> None:
        """Windows завершает сеанс или выключается (WM_QUERYENDSESSION/WM_ENDSESSION)."""
        try:
            self.uptime.mark_windows_shutdown()
        except Exception as e:  # noqa: BLE001
            errlog.report(e, "windows_shutdown")

    def _observe_uptime(self) -> None:
        if self.tests_running:
            return          # тестер сам запускает и останавливает winws2 — это не сессии
        try:
            st = self.status
            procs = [(int(p.pid), float(p.create_time)) for p in st.winws]
            self.uptime.observe(time.time(), procs, st.service == "RUNNING", self.active_name(),
                                self.expected_change())
        except Exception as e:  # noqa: BLE001
            errlog.report(e, "uptime.observe")

    def _open_history(self) -> HistoryDB:
        limit = int(self.config.get("history_limit", 2000) or 2000)
        path = user_data_dir() / "history.sqlite3"
        try:
            db = HistoryDB(path, limit=limit)
        except Exception as e:  # noqa: BLE001 - нет прав на папку и т.п.: работаем в памяти
            errlog.report(e, "HistoryDB")
            db = HistoryDB(Path(":memory:"), limit=limit)
        try:
            if db.migrate_from_config(self.config.results()):
                self._pending_logs.append(("info", "История тестов: перенесены прежние результаты."))
        except Exception as e:  # noqa: BLE001
            errlog.report(e, "history.migrate")
        if db.recovered_from is not None:
            self._pending_logs.append(
                ("warn", f"Файл истории был повреждён и сохранён как {db.recovered_from.name}; "
                         "создана новая история."))
        return db

    # ------------------------------------------------------------------ запуск
    def bootstrap(self) -> None:
        for w in self.info.warnings:
            self.log("warn", w)
        for level, text in self._pending_logs:
            self.log(level, text)
        self._pending_logs.clear()
        if not self.strategies:
            self.log("error", "В папке запрета не найдено ни одного general*.bat.")
        self.reload_settings()
        self.probe.start()
        self._poller.start()
        self._metrics_timer.start()
        if self.auto_update:
            self.check_updates(manual=False)
        try:
            self._check_versions()
        except Exception as e:  # noqa: BLE001
            errlog.report(e, "check_versions")

    def shutdown(self) -> None:
        self._metrics_timer.stop()
        self._poller.stop()
        self.probe.stop()
        for db in (self.history, self.sessions_db):
            try:
                db.close()
            except Exception:  # noqa: BLE001
                pass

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
            self._last_task_end = time.time()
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
            with self._health_lock:
                self.health.reset()
            if not self.is_active and not self.expected_change() and not self._first_status:
                self.toast(notifications.ERRORS, "zapret:unexpected", "Запрет остановился неожиданно",
                           "Процесс winws2.exe или служба zapret перестали работать без команды из Painkillers.", 60)
                self.log("error", "Запрет остановился неожиданно.")
            if self.is_active:
                self.probe.reset()
        elif self._first_status is False and self.is_active and not was_active:
            self.probe.set_active(True)
        self._observe_uptime()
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
        if strategy.custom and not self._confirm_custom_launch(strategy):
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
                self.toast(notifications.ZAPRET, "zapret:start", "Запрет запущен",
                           f"Стратегия: {name}", 10)
            elif res is not None:
                self.uptime.record_start_failure(name, res.message, time.time())
                self.toast(notifications.ERRORS, "zapret:startfail", "Не удалось запустить запрет",
                           res.message[:200], 30)
                notify(self.window, "Не удалось запустить стратегию", res.message)
            self._poke()
            self.strategies_changed.emit()

        self.run_task(lambda log: processes.start_strategy(self.paths, strategy, log), done)

    def stop_strategy(self) -> None:
        if self.locked:
            return

        def done(res, err):
            if res is False:
                self.toast(notifications.ERRORS, "zapret:stopfail", "Не удалось остановить запрет",
                           "winws2.exe не завершился. Закройте его в диспетчере задач.", 30)
                notify(self.window, "Не удалось остановить",
                       "winws2.exe не завершился. Закройте его в диспетчере задач.")
            else:
                self.toast(notifications.ZAPRET, "zapret:stop", "Запрет остановлен", "", 10)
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
        if strategy.custom:
            notify(self.window, "Автозапуск",
                   "Службу можно создавать только для стратегий запрета. Для своей стратегии "
                   "используйте обычный запуск.")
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
                self.toast(notifications.ZAPRET, "svc:installed", "Служба zapret установлена",
                           f"Стратегия: {name}. Запуск при старте Windows.", 10)
            else:
                self.uptime.record_start_failure(name, "Не удалось установить службу", time.time())
                self.toast(notifications.ERRORS, "svc:installfail", "Не удалось установить службу",
                           "Подробности — в журнале (раздел «Сервис»).", 30)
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
            if err is not None:
                self.toast(notifications.ERRORS, "svc:removefail", "Не удалось удалить службы",
                           str(err)[:200], 30)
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
                self.toast(notifications.UPDATES, f"upd:zapret:{res.remote}", "Новая версия запрета",
                           f"Доступна версия {res.remote} (установлена {res.local}).", 86400)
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
        try:
            self.uptime.pause(time.time())
        except Exception as e:  # noqa: BLE001
            errlog.report(e, "uptime.pause")
        self.tests_running = True
        self._emit_lock()
        self._recorder = RunRecorder(self.history, kind)
        run = tester.TestRun(self.paths, kind, selected_files,
                             on_event=lambda ev: self._test_in.emit(ev), log=self.log,
                             on_line=self._recorder.on_line)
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
        self.last_run_summary = None
        if self._recorder is not None:
            try:
                self._recorder.finish(cancelled)
                self.last_run_summary = self._recorder.summary()
            except Exception as e:  # noqa: BLE001
                errlog.report(e, "RunRecorder.finish")
            self._recorder = None
            self.history_changed.emit()
        self.tests_running = False
        self._last_task_end = time.time()
        self._emit_lock()
        self._toast_test_result(cancelled)
        self.test_finished.emit(rc, cancelled)
        self.strategies_changed.emit()
        self._poke()

    def _toast_test_result(self, cancelled: bool) -> None:
        sm = self.last_run_summary or {}
        rid = sm.get("run_id") or str(time.time())
        T = notifications.TESTING
        if cancelled:
            self.toast(T, f"test:{rid}", "Тестирование прервано",
                       f"Сохранено результатов: {sm.get('total', 0)}.", 10)
        elif not sm.get("total"):
            self.toast(T, f"test:{rid}", "Тестирование завершилось без результатов",
                       "Подробности — в журнале.", 10)
        elif sm.get("all_failed"):
            self.toast(T, f"test:{rid}", "Все тесты неудачны",
                       f"Проверено стратегий: {sm['total']}, ни одна не прошла.", 10)
        else:
            best = sm.get("best")
            body = f"Успешно: {sm.get('ok', 0)} из {sm.get('total', 0)}."
            if best:
                body = f"Лучшая стратегия: {best}. " + body
            self.toast(T, f"test:{rid}", "Тестирование завершено", body, 10)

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
