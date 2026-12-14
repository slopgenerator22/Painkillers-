"""Избранное, скрытые и пользовательские стратегии (без Qt).

Всё хранится в отдельном JSON в папке данных Painkillers. Оригинальные .bat запрета не
изменяются; импортированные BAT используются «на месте» (копий и перезаписи файлов нет).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

MAX_BAT_SIZE = 1_000_000
_WINWS_RE = re.compile(r"winws2?(\.exe)?", re.I)
# команды, которые стратегии запрета обычно не используют — показываем как предупреждение
_RISKY = [
    ("del / erase", re.compile(r"(?im)^\s*@?(del|erase)\b")),
    ("rd / rmdir", re.compile(r"(?im)^\s*@?(rd|rmdir)\b")),
    ("format", re.compile(r"(?im)^\s*@?format\b")),
    ("powershell", re.compile(r"(?i)\bpowershell(\.exe)?\b")),
    ("curl / wget / bitsadmin", re.compile(r"(?i)\b(curl|wget|bitsadmin)(\.exe)?\b")),
    ("reg add/delete", re.compile(r"(?i)\breg(\.exe)?\s+(add|delete|import)\b")),
    ("shutdown", re.compile(r"(?im)^\s*@?shutdown\b")),
    ("taskkill (не winws)", re.compile(r"(?i)taskkill(?![^\r\n]*winws)")),
    ("net user / schtasks", re.compile(r"(?i)\b(net\s+user|schtasks)\b")),
]


class MetaError(Exception):
    pass


class DuplicateError(MetaError):
    pass


@dataclass
class Validation:
    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)   # подозрительные команды и т.п.
    size: int = 0
    sha256: str = ""
    lines: int = 0


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def validate_bat(path: Path) -> Validation:
    v = Validation(False)
    path = Path(path)
    if path.suffix.lower() not in (".bat", ".cmd"):
        v.errors.append("Файл должен иметь расширение .bat или .cmd.")
        return v
    try:
        if not path.is_file():
            v.errors.append("Файл не найден или это не файл.")
            return v
        v.size = path.stat().st_size
        if v.size == 0:
            v.errors.append("Файл пуст.")
            return v
        if v.size > MAX_BAT_SIZE:
            v.errors.append("Файл слишком большой для BAT-стратегии (больше 1 МБ).")
            return v
        data = path.read_bytes()
    except OSError as e:
        v.errors.append(f"Файл недоступен: {e}")
        return v
    if b"\x00" in data[:4096] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        v.errors.append("Файл не похож на текстовый скрипт.")
        return v
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16", errors="replace")
    else:
        text = data.decode("utf-8-sig", errors="replace")
    v.lines = len(text.splitlines())
    v.sha256 = hashlib.sha256(data).hexdigest()
    if not _WINWS_RE.search(text):
        v.errors.append("В файле нет вызова winws / winws2 — это не похоже на стратегию запрета.")
        return v
    for title, rx in _RISKY:
        if rx.search(text):
            v.warnings.append(title)
    v.ok = True
    return v


def _norm(path: Path) -> str:
    try:
        return os.path.normcase(str(Path(path).resolve()))
    except OSError:
        return os.path.normcase(str(path))


class StrategyMeta:
    """Потокобезопасное JSON-хранилище с атомарной записью и копией битого файла."""

    VERSION = 1

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self.data: dict = {}
        self.load()

    # --- файл ---------------------------------------------------------------
    def load(self) -> None:
        with self._lock:
            d: dict = {}
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(d, dict):
                    raise ValueError("not an object")
            except FileNotFoundError:
                d = {}
            except (OSError, ValueError):
                try:   # битый файл сохраняем рядом, чтобы ничего не потерять
                    self.path.replace(self.path.with_name(f"{self.path.name}.corrupt-{int(time.time())}"))
                except OSError:
                    pass
                d = {}
            self.data = {
                "version": self.VERSION,
                "favorites": [x for x in d.get("favorites", []) if isinstance(x, str)],
                "hidden": [x for x in d.get("hidden", []) if isinstance(x, str)],
                "notes": {k: str(v) for k, v in (d.get("notes") or {}).items()
                          if isinstance(k, str)} if isinstance(d.get("notes"), dict) else {},
                "custom": [c for c in d.get("custom", []) if isinstance(c, dict)
                           and c.get("id") and c.get("path") and c.get("name")],
                "trusted": {k: str(v) for k, v in (d.get("trusted") or {}).items()}
                if isinstance(d.get("trusted"), dict) else {},
            }

    def save(self) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(tmp, self.path)
            except OSError as e:
                raise MetaError(f"Не удалось сохранить настройки стратегий: {e}") from e

    # --- избранное / скрытые / заметки ---------------------------------------
    def is_favorite(self, name: str) -> bool:
        return name in self.data["favorites"]

    def set_favorite(self, name: str, on: bool) -> None:
        with self._lock:
            favs = self.data["favorites"]
            if on and name not in favs:
                favs.append(name)
            elif not on and name in favs:
                favs.remove(name)
            self.save()

    def is_hidden(self, name: str) -> bool:
        return name in self.data["hidden"]

    def set_hidden(self, name: str, on: bool) -> None:
        with self._lock:
            hid = self.data["hidden"]
            if on and name not in hid:
                hid.append(name)
            elif not on and name in hid:
                hid.remove(name)
            self.save()

    def note(self, name: str) -> str:
        return self.data["notes"].get(name, "")

    def set_note(self, name: str, text: str) -> None:
        with self._lock:
            text = text.strip()
            if text:
                self.data["notes"][name] = text[:2000]
            else:
                self.data["notes"].pop(name, None)
            self.save()

    # --- пользовательские стратегии -----------------------------------------
    def customs(self) -> list[dict]:
        return list(self.data["custom"])

    def find_custom(self, cid: str) -> dict | None:
        return next((c for c in self.data["custom"] if c["id"] == cid), None)

    def unique_key(self, base: str, taken: set[str]) -> str:
        key = base
        if key in taken:
            key = f"{base} (свой)"
        n = 2
        while key in taken:
            key = f"{base} (свой {n})"
            n += 1
        return key

    def add_custom(self, path: Path, *, taken_names: set[str], known_paths: set[str] = frozenset(),
                   display: str | None = None, description: str = "") -> dict:
        """Добавляет BAT. known_paths — уже обнаруженные стратегии запрета (нормализованные пути)."""
        path = Path(path)
        v = validate_bat(path)
        if not v.ok:
            raise MetaError(" ".join(v.errors))
        norm = _norm(path)
        if norm in known_paths:
            raise DuplicateError("Этот файл уже входит в список стратегий запрета.")
        with self._lock:
            for c in self.data["custom"]:
                if _norm(Path(c["path"])) == norm:
                    raise DuplicateError(f"Этот файл уже импортирован как «{c['display'] or c['name']}».")
                if c.get("sha256") == v.sha256:
                    raise DuplicateError("Файл с таким же содержимым уже импортирован "
                                         f"(«{c['display'] or c['name']}»).")
            taken = set(taken_names) | {c["name"] for c in self.data["custom"]}
            entry = {
                "id": uuid.uuid4().hex[:12],
                "path": str(path),
                "name": self.unique_key(path.stem, taken),
                "display": (display or "").strip(),
                "description": description.strip(),
                "sha256": v.sha256,
                "added": time.time(),
            }
            self.data["custom"].append(entry)
            self.save()
            return entry

    def update_custom(self, cid: str, *, display: str | None = None,
                      description: str | None = None) -> None:
        with self._lock:
            c = self.find_custom(cid)
            if not c:
                raise MetaError("Стратегия не найдена.")
            if display is not None:
                c["display"] = display.strip()[:80]
            if description is not None:
                c["description"] = description.strip()[:2000]
            self.save()

    def remove_custom(self, cid: str) -> dict | None:
        """Убирает стратегию из списка. Файл на диске не удаляется."""
        with self._lock:
            c = self.find_custom(cid)
            if not c:
                return None
            self.data["custom"].remove(c)
            for key in ("favorites", "hidden"):
                if c["name"] in self.data[key]:
                    self.data[key].remove(c["name"])
            self.data["notes"].pop(c["name"], None)
            self.data["trusted"].pop(cid, None)
            self.save()
            return c

    # --- доверие (предупреждение перед первым запуском) ------------------------
    def is_trusted(self, cid: str, sha256: str) -> bool:
        return bool(sha256) and self.data["trusted"].get(cid) == sha256

    def trust(self, cid: str, sha256: str) -> None:
        with self._lock:
            self.data["trusted"][cid] = sha256
            self.save()
