"""Снимает скриншоты всех четырёх экранов без показа окна (QT_QPA_PLATFORM=offscreen).

    python tools/offscreen_check.py [папка_запрета] [папка_для_png]

Работает и на Linux/macOS: службы Windows там недоступны, но интерфейс строится.
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication  # noqa: E402

from painkillers.core.config import Config  # noqa: E402
from painkillers.core.paths import RepoPaths, find_repo  # noqa: E402
from painkillers.ui import theme  # noqa: E402
from painkillers.ui.context import AppContext  # noqa: E402
from painkillers.ui.main_window import MainWindow  # noqa: E402


def main() -> int:
    repo = Path(sys.argv[1]) if len(sys.argv) > 1 else find_repo()
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("screens")
    if not repo:
        print("Папка запрета не найдена")
        return 1
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    family = theme.install(app)
    print("Шрифт:", family)
    import tempfile
    cfg = Config(Path(tempfile.mkdtemp()) / "config.json")
    ctx = AppContext(RepoPaths(repo), cfg)
    win = MainWindow(ctx)
    win.show()
    ctx.bootstrap()
    for _ in range(5):
        app.processEvents()
    for size in ((880, 560), (760, 520)):
        win.resize(*size)
        for i, name in enumerate(("home", "strategies", "service", "tests")):
            win.set_tab(i)
            app.processEvents()
            win.grab().save(str(out / f"{name}_{size[0]}x{size[1]}.png"))
    ctx.shutdown()
    print("Скриншоты:", out.resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
