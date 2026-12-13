@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

where python >nul 2>nul || (echo Python 3.10+ не найден в PATH & exit /b 1)

if not exist .venv (
    python -m venv .venv || exit /b 1
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip || exit /b 1
python -m pip install -r requirements-build.txt || exit /b 1

if not exist assets\fonts\GeistMono-Regular.ttf (
    echo Загружаю шрифт Geist Mono...
    python tools\fetch_font.py || echo Не удалось загрузить шрифт: будет использован системный моноширинный.
)

pyinstaller --noconfirm --clean Painkillers.spec || exit /b 1
echo.
echo Готово: dist\Painkillers.exe
endlocal
