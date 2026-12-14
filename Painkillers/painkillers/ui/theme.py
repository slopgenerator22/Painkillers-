"""Тёмная минималистичная тема: цвета, шрифт Geist Mono (с запасным моноширинным), QSS."""
from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication

from ..core.paths import resource_dir

BG = "#000000"
CARD = "#1c1c1c"
CHIP = "#2e2e2e"
TEXT = "#f2f2f2"
MUTED = "#9a9a9a"
BORDER = "#4a4a4a"
LIME = "#e6ff4d"
CORAL = "#ff8a7a"
AMBER = "#ffc46b"

TONE_COLORS = {"lime": LIME, "amber": AMBER, "coral": CORAL}

FALLBACK_FAMILIES = ["Cascadia Mono", "Consolas", "Lucida Console", "Courier New"]


def load_fonts() -> str:
    """Регистрирует шрифты из assets/fonts и возвращает имя семейства для интерфейса.

    Geist Mono берётся из папки assets/fonts (кладётся туда tools/fetch_font.py).
    Если шрифта нет или в нём нет кириллицы, используется системный моноширинный.
    """
    fonts_dir = resource_dir() / "assets" / "fonts"
    found: list[str] = []
    if fonts_dir.is_dir():
        for f in sorted(list(fonts_dir.glob("*.ttf")) + list(fonts_dir.glob("*.otf"))):
            fid = QFontDatabase.addApplicationFont(str(f))
            if fid < 0:
                continue
            for fam in QFontDatabase.applicationFontFamilies(fid):
                if fam.lower().startswith("geist mono") and fam not in found:
                    found.append(fam)
    # Предпочитаем семейство ровно «Geist Mono» (Regular), а не «Geist Mono Medium».
    geist = next((f for f in found if f.lower() == "geist mono"), found[0] if found else None)
    if geist:
        systems = QFontDatabase.writingSystems(geist)
        if QFontDatabase.WritingSystem.Cyrillic in systems:
            return geist
    installed = set(QFontDatabase.families())
    for fam in FALLBACK_FAMILIES:
        if fam in installed:
            return fam
    return "monospace"


def apply_palette(app: QApplication) -> None:
    pal = QPalette()
    roles = {
        QPalette.ColorRole.Window: BG,
        QPalette.ColorRole.WindowText: TEXT,
        QPalette.ColorRole.Base: CARD,
        QPalette.ColorRole.AlternateBase: CHIP,
        QPalette.ColorRole.Text: TEXT,
        QPalette.ColorRole.Button: CHIP,
        QPalette.ColorRole.ButtonText: TEXT,
        QPalette.ColorRole.ToolTipBase: CARD,
        QPalette.ColorRole.ToolTipText: TEXT,
        QPalette.ColorRole.Highlight: LIME,
        QPalette.ColorRole.HighlightedText: "#000000",
        QPalette.ColorRole.PlaceholderText: MUTED,
    }
    for role, color in roles.items():
        pal.setColor(role, QColor(color))
    app.setPalette(pal)


def install(app: QApplication) -> str:
    family = load_fonts()
    font = QFont(family)
    font.setPixelSize(13)
    app.setFont(font)
    apply_palette(app)
    app.setStyleSheet(build_qss(family))
    return family


_QSS = """
* { font-family: "@FAMILY@"; }
QWidget { color: @TEXT@; font-size: 13px; }
QMainWindow, QDialog, QMessageBox { background: @BG@; }
QMessageBox, QDialog#picker { background: @CARD@; }
QLabel { background: transparent; }
QLabel[role="title"] { font-size: 34px; font-weight: 500; }
QLabel[role="h"] { font-size: 15px; font-weight: 500; }
QLabel[role="muted"] { color: @MUTED@; }
QLabel[role="small"] { color: @MUTED@; font-size: 12px; }
QLabel[role="caps"] { color: @MUTED@; font-size: 11px; }
QLabel[role="big"] { font-size: 30px; font-weight: 500; }
QLabel[tone="lime"] { color: @LIME@; }
QLabel[tone="amber"] { color: @AMBER@; }
QLabel[tone="coral"] { color: @CORAL@; }

QFrame#card { background: @CARD@; border-radius: 22px; }
QFrame#metric { background: @CHIP@; border-radius: 18px; }
QFrame#row { background: @CARD@; border-radius: 20px; }
QFrame#card[clickable="true"]:hover { background: #232323; }
QFrame#metric[clickable="true"]:hover { background: #383838; }

QLabel[chip="off"] { background: @CHIP@; color: @TEXT@; }
QLabel[chip="on"] { background: @LIME@; color: #000000; }
QLabel[chip="bad"] { background: transparent; color: @CORAL@; border: 1px solid @CORAL@; }

QPushButton {
  background: transparent; color: @TEXT@; border: 1px solid @BORDER@;
  border-radius: 18px; padding: 0 20px; min-height: 36px;
}
QPushButton:hover { border-color: @TEXT@; }
QPushButton:disabled { color: #5c5c5c; border-color: #2e2e2e; }
QPushButton[variant="primary"] { background: @TEXT@; color: #000000; border: 1px solid @TEXT@; }
QPushButton[variant="primary"]:hover { background: #ffffff; }
QPushButton[variant="primary"]:disabled { background: #3a3a3a; color: #777777; border-color: #3a3a3a; }
QPushButton[variant="lime"] { background: @LIME@; color: #000000; border: 1px solid @LIME@; }
QPushButton[variant="danger"] { color: @CORAL@; border-color: @CORAL@; }
QPushButton[variant="danger"]:hover { background: #2a1a17; border-color: @CORAL@; }
QPushButton[variant="danger"]:disabled { color: #6b4a44; border-color: #3a2a27; }
QPushButton[variant="nav"] { color: @TEXT@; padding: 0 22px; }
QPushButton[variant="nav"]:checked { background: @TEXT@; color: #000000; border-color: @TEXT@; }
QPushButton[variant="filter"] { padding: 0 16px; }
QPushButton[variant="filter"]:checked { background: @LIME@; color: #000000; border-color: @LIME@; }
QPushButton[variant="chip"] { background: @CHIP@; border: none; color: @TEXT@; padding: 0 14px; }
QPushButton[variant="chip_on"] { background: @LIME@; border: none; color: #000000; padding: 0 14px; }

QPushButton#power { background: @TEXT@; color: #000000; border: none; font-size: 18px; padding: 0; }
QPushButton#power:hover { background: #ffffff; }
QPushButton#power[on="true"] { background: @LIME@; }
QPushButton#power:disabled { background: #3a3a3a; color: #777777; }

QLineEdit {
  background: @CARD@; border: none; border-radius: 21px; padding: 0 18px;
  color: @TEXT@; selection-background-color: @LIME@; selection-color: #000000;
}

QTextEdit#log {
  background: @CARD@; border: none; border-radius: 20px; padding: 8px 12px;
  color: @MUTED@; font-size: 12px;
}

QProgressBar { background: @CHIP@; border: none; border-radius: 4px; color: transparent; }
QProgressBar::chunk { background: @LIME@; border-radius: 4px; }

QMenu {
  background: @CARD@; border: 1px solid @BORDER@; border-radius: 12px; padding: 6px;
  menu-scrollable: 1;
}
QMenu::item { padding: 8px 20px; border-radius: 8px; color: @TEXT@; }
QMenu::item:selected { background: @CHIP@; }
QMenu::item:disabled { color: #5c5c5c; }
QMenu::separator { height: 1px; background: @BORDER@; margin: 6px 8px; }

QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QScrollBar:vertical { background: transparent; width: 8px; margin: 0; }
QScrollBar::handle:vertical { background: @BORDER@; border-radius: 4px; min-height: 30px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }

QListWidget { background: transparent; border: none; outline: 0; }
QListWidget::item { padding: 8px 10px; border-radius: 10px; }
QListWidget::item:hover { background: @CHIP@; }
QListView::indicator {
  width: 16px; height: 16px; border-radius: 8px; border: 1px solid @BORDER@; background: transparent;
}
QListView::indicator:checked { background: @LIME@; border-color: @LIME@; }
QTableWidget, QTableView {
  background: @CARD@; border: none; border-radius: 20px; gridline-color: transparent;
  color: @TEXT@; outline: 0; selection-background-color: #2e2e2e; selection-color: @TEXT@;
}
QTableWidget::item { padding: 6px 10px; border: none; }
QTableWidget::item:selected { background: #2e2e2e; color: @TEXT@; }
QHeaderView { background: transparent; }
QHeaderView::section {
  background: transparent; color: @MUTED@; border: none; padding: 8px 10px; font-weight: normal;
}
QTableCornerButton::section { background: transparent; border: none; }
QDialog#detail { background: #0e0e0e; }
QPlainTextEdit#raw {
  background: @CARD@; border: none; border-radius: 16px; padding: 8px 12px; color: @MUTED@;
  font-size: 12px;
}
QToolTip { background: @CARD@; color: @TEXT@; border: 1px solid @BORDER@; padding: 4px 8px; }
"""


def build_qss(family: str) -> str:
    tokens = {
        "@FAMILY@": family, "@BG@": BG, "@CARD@": CARD, "@CHIP@": CHIP, "@TEXT@": TEXT,
        "@MUTED@": MUTED, "@BORDER@": BORDER, "@LIME@": LIME, "@CORAL@": CORAL, "@AMBER@": AMBER,
    }
    qss = _QSS
    for k, v in tokens.items():
        qss = qss.replace(k, v)
    return qss
