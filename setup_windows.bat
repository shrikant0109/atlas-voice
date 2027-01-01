@echo off
setlocal
cd /d "%~dp0"

echo ============================================
echo   Atlas Voice - Windows 10/11 Setup
echo ============================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python is not installed or not on PATH.
    echo Please install Python 3.10-3.12 from https://www.python.org/downloads/
    echo Make sure to check "Add Python to PATH" during installation.
    pause
    exit /b 1
)

if not exist ".venv" (
    echo [1/4] Creating virtual environment (.venv)...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
) else (
    echo [1/4] Virtual environment already exists.
)

echo [2/4] Upgrading pip and installing dependencies...
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed to install some dependencies. Check the output above.
    pause
    exit /b 1
)

if not exist ".env" (
    echo [3/4] Creating .env from .env.example...
    copy ".env.example" ".env" >nul
) else (
    echo [3/4] .env already exists.
)

echo [4/4] Optional: Download offline wake-word model (~40 MB)?
echo       Recommended for instant, zero-CPU always-listening "Hey Atlas" detection.
set /p DOWNLOAD_VOSK="Download offline Vosk model now? (Y/n): "
if /i "%DOWNLOAD_VOSK%"=="" set DOWNLOAD_VOSK=Y
if /i "%DOWNLOAD_VOSK%"=="Y" (
    python download_vosk_model.py
)

echo.
echo ============================================
echo   Setup complete!
echo   1. Open .env and paste your GEMINI_API_KEY
echo      (Free key: https://aistudio.google.com/apikey)
echo   2. Double-click run_atlas.bat to launch!
echo ============================================
pause
