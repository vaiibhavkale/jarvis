@echo off
rem Tests the connection to the AI model and writes what came back to logs\brain-test.json
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run setup.bat first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m pip install --quiet websockets
".venv\Scripts\python.exe" -m jarvis --brain-test
echo.
echo Done. Tell Claude the test has run.
pause
