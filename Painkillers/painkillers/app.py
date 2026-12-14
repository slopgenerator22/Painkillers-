from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from .core.config import Config
from .core.constants import APP_NAME
from .core.paths import RepoPaths, find_repo, is_repo, user_data_dir
from pathlib import Path


def _ask_repo(app: QApplication) -> Path | None:
    """Папка с запретом не найдена рядом с приложением — просим указать вручную."""
    box = QMessageBox()
    box.setWindowTitle(APP_NAME)
    box.setText("Не найдена папка с запретом (service.bat, bin, lists, utils).\n\n"
                "Распакуйте архив zapret-discord-youtube рядом с Painkillers.exe "
                "(или положите Painkillers.exe внутрь этой папки) либо укажите папку вручную.")
    pick = box.addButton("Указать папку…", QMessageBox.ButtonRole.AcceptRole)
    box.addButton("Выход", QMessageBox.ButtonRole.RejectRole)
    while True:
        box.exec()
        if box.clickedButton() is not pick:
            return None
        d = QFileDialog.getExistingDirectory(None, "Папка zapret-discord-youtube")
        if not d:
            continue
        if is_repo(Path(d)):
            return Path(d)
        QMessageBox.warning(None, APP_NAME, "В этой папке нет service.bat и папки bin.")


def main(argv: list[str] | None = None) -> int:
    from .core import errlog
    from .ui import theme
    from .ui.context import AppContext
    from .ui.main_window import MainWindow

    errlog.install(user_data_dir() / "errors.log")
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    theme.install(app)

    config = Config(user_data_dir() / "config.json")
    root = find_repo(config.get("repo"))
    if root is None:
        root = _ask_repo(app)
        if root is None:
            return 1
        config.set("repo", str(root))

    ctx = AppContext(RepoPaths(root), config)
    win = MainWindow(ctx)
    win.show()
    ctx.bootstrap()
    win.show_startup_problems()
    app.aboutToQuit.connect(ctx.shutdown)
    return app.exec()
