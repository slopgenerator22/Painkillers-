from __future__ import annotations

import re
import sys
import time
from datetime import datetime
from typing import Callable

IS_WIN = sys.platform == "win32"

# Функция журнала: log(уровень, текст). Уровни: info, ok, warn, error, cmd.
LogFn = Callable[[str, str], None]


def null_log(level: str, text: str) -> None:  # pragma: no cover - заглушка
    pass


def natural_key(name: str):
    """Естественная сортировка, как в service.bat (числа дополняются нулями)."""
    return [
        ((0, int(part), "") if part.isdigit() else (1, 0, part.lower()))
        for part in re.split(r"(\d+)", name)
        if part != ""
    ]


def relative_day_ru(ts: float, now: float | None = None) -> str:
    """«сегодня», «вчера», «3 дн. назад», «на прошлой неделе» или дата."""
    now = time.time() if now is None else now
    d_then = datetime.fromtimestamp(ts).date()
    d_now = datetime.fromtimestamp(now).date()
    days = (d_now - d_then).days
    if days <= 0:
        return "сегодня"
    if days == 1:
        return "вчера"
    if days < 7:
        return f"{days} дн. назад"
    if days < 14:
        return "на прошлой неделе"
    return d_then.strftime("%d.%m.%Y")


_ERROR_RE = re.compile(r"(error|ошибк|failed|не удалось|\[x\])", re.I)


def looks_like_error(line: str) -> bool:
    return bool(_ERROR_RE.search(line))
