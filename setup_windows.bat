@echo off
setlocal
cd /d "%~dp0"

echo ============================================
echo   Atlas Voice - Windows 10/11 Setup
echo ============================================
echo.

set "PY_CMD="
where python >nul 2>nul
if not errorlevel 1 (
    set "PY_CMD=python"
) else (
    where py >nul 2>nul
    if not errorlevel 1 (
        set "PY_CMD=py"
    )
)

if "%PY_CMD%"=="" (
    echo [ERROR] Python is not installed or not on PATH.
    echo Please install Python 3.10-3.13 from https://www.python.org/downloads/
    echo Make sure to check "Add Python to PATH" during installation.
    pause
    exit /b 1
)

echo Using Python command: %PY_CMD%
%PY_CMD% --version

if not exist ".venv\Scripts\python.exe" (
    echo [1/5] Creating virtual environment (.venv)...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
) else (
    echo [1/5] Virtual environment already exists.
)

echo [2/5] Upgrading pip and installing core dependencies...
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed to install core dependencies. Check the output above.
    pause
    exit /b 1
)

echo [3/5] Installing optional offline Vosk wake-word engine...
pip install "vosk>=0.3.45"
if errorlevel 1 (
    echo [WARN] Could not install vosk for this Python version.
    echo        Atlas will still work using energy-gated wake word + Ctrl+Alt+Space hotkey!
    set "VOSK_OK=0"
) else (
    set "VOSK_OK=1"
)

if not exist ".env" (
    echo [4/5] Creating .env from .env.example...
    copy ".env.example" ".env" >nul
) else (
    echo [4/5] .env already exists.
)

if "%VOSK_OK%"=="1" (
    echo [5/5] Optional: Download offline wake-word model (~40 MB)?
    echo       Recommended for instant, zero-CPU always-listening "Hey Atlas" detection.
    set /p DOWNLOAD_VOSK="Download offline Vosk model now? (Y/n): "
    if /i "%DOWNLOAD_VOSK%"=="" set DOWNLOAD_VOSK=Y
    if /i "%DOWNLOAD_VOSK%"=="Y" (
        python download_vosk_model.py
    )
) else (
    echo [5/5] Skipping Vosk model download (optional engine unavailable).
)

echo.
echo ============================================
echo   Setup complete!
echo   1. Open .env and paste your GEMINI_API_KEY
echo      (Free key: https://aistudio.google.com/apikey)
echo   2. Double-click run_atlas.bat to launch!
echo ============================================
pause
