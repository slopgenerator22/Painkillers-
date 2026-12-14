"""Системные уведомления Windows (toast) — только уведомления, без значка в трее.

Notifier не зависит от Qt: настройки читаются через переданную функцию, отправка идёт в
отдельном потоке (GUI не блокируется), одинаковые события не повторяются в течение cooldown.
"""
from __future__ import annotations

import os
import queue
import subprocess
import threading
import time
from typing import Callable

from .constants import APP_NAME
from .util import IS_WIN
from .winproc import CREATE_NO_WINDOW

AUMID = "Painkillers.GUI"

# категории -> (заголовок настройки, подсказка)
ZAPRET, ERRORS, TESTING, MONITORING, UPDATES = "zapret", "errors", "testing", "monitoring", "updates"
CATEGORIES = {
    ZAPRET: ("Запуск и остановка", "Запрет запущен или остановлен"),
    ERRORS: ("Ошибки", "Сбой запуска/остановки, неисправность службы"),
    TESTING: ("Тесты", "Завершение, лучшая стратегия, прерывание"),
    MONITORING: ("Мониторинг", "Ухудшение связи, недоступность сервиса, восстановление"),
    UPDATES: ("Обновления", "Новые версии Painkillers и запрета"),
}
DEFAULTS = {"enabled": True, ZAPRET: True, ERRORS: True, TESTING: True, MONITORING: True,
            UPDATES: True, "sensitivity": "normal"}


def load_settings(raw) -> dict:
    out = dict(DEFAULTS)
    if isinstance(raw, dict):
        for k, v in raw.items():
            if k in out and type(v) is type(out[k]):
                out[k] = v
    return out


# --- бэкенд ------------------------------------------------------------------
_PS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$nodes = $xml.GetElementsByTagName('text')
$nodes.Item(0).AppendChild($xml.CreateTextNode($env:PK_TITLE)) | Out-Null
$nodes.Item(1).AppendChild($xml.CreateTextNode($env:PK_BODY)) | Out-Null
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:PK_AUMID).Show($toast)
"""


def register_aumid() -> bool:
    """Регистрирует имя приложения для toast в HKCU (без прав администратора)."""
    if not IS_WIN:
        return False
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER,
                              rf"Software\Classes\AppUserModelId\{AUMID}") as k:
            winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
        return True
    except OSError:
        return False


class ToastBackend:
    """Показывает toast через WinRT из PowerShell (работает и из собранного EXE)."""

    def __init__(self) -> None:
        self.available = IS_WIN
        self._registered = False

    def send(self, title: str, body: str) -> bool:
        if not self.available:
            return False
        if not self._registered:
            self._registered = register_aumid()
        env = dict(os.environ, PK_TITLE=title, PK_BODY=body, PK_AUMID=AUMID)
        try:
            r = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-Command", _PS_SCRIPT],
                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW, timeout=20)
            return r.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False


class NullBackend:
    available = False

    def send(self, title: str, body: str) -> bool:  # noqa: ARG002
        return False


# --- уведомитель ---------------------------------------------------------------
class Notifier:
    """notify(category, key, title, body) → True, если уведомление поставлено в очередь."""

    MAX_FAILS = 3

    def __init__(self, settings: Callable[[], dict], backend=None, *,
                 now: Callable[[], float] = time.time, on_unsupported: Callable[[str], None] | None = None,
                 threaded: bool = True):
        self._settings = settings
        self.backend = backend if backend is not None else (ToastBackend() if IS_WIN else NullBackend())
        self._now = now
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()
        self._fails = 0
        self.unsupported = not getattr(self.backend, "available", True)
        self._on_unsupported = on_unsupported
        self._warned = False
        self._q: queue.Queue = queue.Queue(maxsize=50)
        self._threaded = threaded
        self._thread: threading.Thread | None = None
        self.sent: list[tuple[str, str]] = []   # последние отправленные (для диагностики/тестов)

    # --- решение: показывать ли -------------------------------------------
    def allowed(self, category: str) -> bool:
        s = self._settings()
        return bool(s.get("enabled", True)) and bool(s.get(category, True))

    def notify(self, category: str, key: str, title: str, body: str = "",
               cooldown: float = 300.0, force: bool = False) -> bool:
        if not force and not self.allowed(category):
            return False
        now = self._now()
        with self._lock:
            last = self._seen.get(key)
            if last is not None and now - last < cooldown and not force:
                return False                      # дубликат того же события
            self._seen[key] = now
            if len(self._seen) > 500:
                for k in [k for k, t in self._seen.items() if now - t > 3600]:
                    self._seen.pop(k, None)
        if self.unsupported:
            self._warn_once("Системные уведомления недоступны в этой среде.")
            return False
        item = (title[:120], body[:300])
        if not self._threaded:
            self._deliver(*item)
            return True
        try:
            self._q.put_nowait(item)
        except queue.Full:
            return False
        self._ensure_thread()
        return True

    def forget(self, key: str) -> None:
        with self._lock:
            self._seen.pop(key, None)

    # --- доставка ---------------------------------------------------------
    def _ensure_thread(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._worker, daemon=True, name="toast")
        self._thread.start()

    def _worker(self) -> None:
        while True:
            try:
                title, body = self._q.get(timeout=5)
            except queue.Empty:
                return        # поток завершается, пока уведомлений нет (нет «висящих» потоков)
            self._deliver(title, body)

    def _deliver(self, title: str, body: str) -> None:
        try:
            ok = bool(self.backend.send(title, body))
        except Exception:  # noqa: BLE001
            ok = False
        if ok:
            self._fails = 0
            self.sent.append((title, body))
            del self.sent[:-20]
        else:
            self._fails += 1
            if self._fails >= self.MAX_FAILS:
                self.unsupported = True
                self._warn_once("Не удалось показать системное уведомление (3 раза подряд). "
                                "Уведомления отключены до перезапуска.")

    def _warn_once(self, text: str) -> None:
        if not self._warned and self._on_unsupported:
            self._warned = True
            try:
                self._on_unsupported(text)
            except Exception:  # noqa: BLE001
                pass

    def test(self) -> bool:
        """Тестовое уведомление: игнорирует переключатели, но не обходит недоступность среды."""
        self.unsupported = not getattr(self.backend, "available", True)
        self._fails = 0
        return self.notify(ZAPRET, "test", APP_NAME, "Проверка уведомлений: всё работает.",
                           force=True)
