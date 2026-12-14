# -*- mode: python ; coding: utf-8 -*-
# Сборка:  pyinstaller --noconfirm Painkillers.spec     (или build.bat)
from pathlib import Path

block_cipher = None
root = Path(SPECPATH)

datas = []
fonts = root / "assets" / "fonts"
if fonts.is_dir() and (any(fonts.glob("*.ttf")) or any(fonts.glob("*.otf"))):
    datas.append((str(fonts), "assets/fonts"))

a = Analysis(
    [str(root / "run.py")],
    pathex=[str(root)],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    excludes=["tkinter", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
              "PySide6.QtQml", "PySide6.QtQuick", "PySide6.Qt3DCore", "PySide6.QtMultimedia",
              "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtPdf"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Painkillers",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    uac_admin=True,          # манифест requireAdministrator: UAC при каждом запуске
    icon=str(root / "assets" / "icon.ico") if (root / "assets" / "icon.ico").exists() else None,
)
