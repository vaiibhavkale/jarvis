@echo off
rem Starts Jarvis with no console window. Quit from the tray icon or the overlay's right-click menu.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Run setup.bat first.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m jarvis %*
