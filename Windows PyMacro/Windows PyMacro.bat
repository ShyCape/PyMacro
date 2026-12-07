@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv-win\Scripts\python.exe" (
    echo Setting up Windows virtual environment...
    python -m venv .venv-win
    if errorlevel 1 (
        echo Failed to create Python virtual environment. Ensure Python 3.9+ is installed and on PATH.
        pause
        exit /b 1
    )
)

echo Checking and updating dependencies...
".venv-win\Scripts\python.exe" -m pip install --upgrade pip --quiet
".venv-win\Scripts\python.exe" -m pip install --upgrade -r requirements.txt

".venv-win\Scripts\python.exe" -c "import tkinter, pynput, PIL" 2>nul
if errorlevel 1 (
    echo Error: Required dependencies ^(tkinter, pynput, Pillow^) are missing.
    pause
    exit /b 1
)

echo Checking for PyMacro ^& addon updates...
".venv-win\Scripts\python.exe" "%~dp0updater.py"

if exist ".venv-win\Scripts\pythonw.exe" (
    start "" ".venv-win\Scripts\pythonw.exe" "%~dp0app.py"
) else (
    ".venv-win\Scripts\python.exe" "%~dp0app.py"
)
