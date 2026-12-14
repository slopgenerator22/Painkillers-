"""Выполнение функций в фоновом потоке с возвратом результата в GUI-поток."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from ..core import errlog


class _Signals(QObject):
    done = Signal(object, object)   # результат, ошибка


class _Job(QRunnable):
    def __init__(self, fn: Callable, signals: _Signals):
        super().__init__()
        self.fn = fn
        self.signals = signals
        self.setAutoDelete(True)

    def run(self) -> None:
        try:
            res, err = self.fn(), None
        except Exception as e:  # noqa: BLE001
            res, err = None, e
            errlog.report(e, "bg job")
        try:
            self.signals.done.emit(res, err)
        except RuntimeError:
            pass  # получатель уже уничтожен


def run_bg(owner: QObject, fn: Callable, callback: Callable[[object, object], None]) -> None:
    """fn выполняется в пуле потоков, callback(result, error) — в потоке owner."""
    sig = _Signals(owner)
    sig.done.connect(lambda r, e: (callback(r, e), sig.deleteLater()))
    QThreadPool.globalInstance().start(_Job(fn, sig))
