@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found. Run setup_windows.bat first!
    pause
    exit /b 1
)

call .venv\Scripts\activate.bat
python -m atlas.app
if errorlevel 1 (
    echo.
    echo Atlas exited with an error. Check logs in %USERPROFILE%\.atlas_voice\atlas.log
    pause
)
