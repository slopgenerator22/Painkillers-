from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .util import natural_key


@dataclass(frozen=True)
class Strategy:
    file: Path
    custom: bool = False            # импортированный пользователем BAT (файл лежит где угодно)
    key: str | None = None          # уникальное имя (для своих стратегий; иначе — имя файла)
    display: str | None = None      # отображаемое имя, если пользователь его задал
    custom_id: str | None = None
    description: str = ""
    missing: bool = False           # файл своей стратегии пропал с диска

    @property
    def name(self) -> str:
        return self.key or self.file.stem  # «general (ALT)»

    @property
    def title(self) -> str:
        return self.display or self.name

    @property
    def workdir(self) -> Path:
        return self.file.parent

    @property
    def filename(self) -> str:
        return self.file.name


# Ключи фильтров: подпись -> функция проверки по имени. Список стратегий
# всегда строится сканированием, здесь только правила группировки.
FILTERS = [
    ("ALT", lambda n: re.search(r"\bALT\d*\b", n, re.I) is not None),
    ("FAKE", lambda n: "FAKE" in n.upper()),
    ("FAKE TLS AUTO", lambda n: "FAKE TLS AUTO" in n.upper()),
    ("Экспериментальные", lambda n: re.search(r"\bEXP\w*\b", n, re.I) is not None),
]


def discover(root: Path) -> list[Strategy]:
    """Ищет general*.bat в корне запрета (регистр не важен), порядок — как в service.bat."""
    try:
        files = [
            p for p in root.iterdir()
            if p.is_file() and p.suffix.lower() == ".bat" and p.name.lower().startswith("general")
        ]
    except OSError:
        return []
    files.sort(key=lambda p: natural_key(p.name))
    return [Strategy(p) for p in files]


def with_customs(found: list[Strategy], customs: list[dict]) -> list[Strategy]:
    """Обнаруженные стратегии запрета + импортированные (из метаданных), без повторов имён."""
    out = list(found)
    taken = {s.name for s in out}
    for c in customs:
        name = c["name"]
        if name in taken:
            continue
        taken.add(name)
        f = Path(c["path"])
        out.append(Strategy(f, True, name, c.get("display") or None, c["id"],
                            c.get("description", ""), not f.is_file()))
    return out


def matches_filter(strategy: Strategy, key: str | None) -> bool:
    if not key:
        return True
    for label, fn in FILTERS:
        if label == key:
            return fn(strategy.name)
    return True


def matches_query(strategy: Strategy, query: str) -> bool:
    q = query.strip().lower()
    return not q or q in strategy.name.lower() or q in strategy.title.lower()
