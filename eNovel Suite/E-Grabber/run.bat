@echo off
REM ============================================================
REM  E-Grabber setup / launcher
REM  - Creates the virtual environment and installs libraries
REM  - Then starts the app WITHOUT a console window (pythonw)
REM  Tip: after the first run, just double-click E-Grabber.vbs
REM ============================================================
cd /d "%~dp0"

if not exist "venv\Scripts\pythonw.exe" (
    python --version >nul 2>&1
    if errorlevel 1 (
        echo [ERROR] Python khong duoc tim thay!
        echo Vui long cai dat Python 3.10+ tu: https://www.python.org/downloads/
        pause
        exit /b 1
    )
    echo [INFO] Dang tao moi truong ao...
    python -m venv venv
)

echo [INFO] Dang kiem tra thu vien...
"venv\Scripts\python.exe" -m pip install -r requirements.txt --quiet --disable-pip-version-check
if errorlevel 1 (
    echo [ERROR] Cai dat thu vien that bai.
    pause
    exit /b 1
)

echo [INFO] Dang khoi dong E-Grabber...
start "" "venv\Scripts\pythonw.exe" "%~dp0main.py"
exit /b 0
