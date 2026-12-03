@echo off
setlocal
cd /d "%~dp0"
echo.
echo  Jarvis setup
echo  ============
echo.

rem --- find Python 3.11 - 3.13
set "PY="
for %%V in (3.12 3.13 3.11) do (
    if not defined PY (
        py -%%V -c "import sys" >nul 2>&1 && set "PY=py -%%V"
    )
)
if not defined PY (
    python -c "import sys; raise SystemExit(0 if (3,11) <= sys.version_info[:2] <= (3,13) else 1)" >nul 2>&1 && set "PY=python"
)
if not defined PY (
    echo  Python 3.11, 3.12 or 3.13 was not found.
    echo  Install it from https://www.python.org/downloads/windows/ ^(tick "Add python.exe to PATH"^)
    echo  or run:  winget install Python.Python.3.12
    echo  then run setup.bat again.
    pause
    exit /b 1
)
echo  Using: %PY%

if not exist ".venv\Scripts\python.exe" (
    echo  Creating virtual environment ...
    %PY% -m venv .venv || goto :fail
)

echo  Installing packages ^(a few minutes the first time^) ...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :fail

echo  Downloading speech models ^(about 530 MB, one time^) ...
".venv\Scripts\python.exe" -m jarvis --download-models || goto :fail

echo.
echo  Done. Start Jarvis with run.bat
echo.
pause
exit /b 0

:fail
echo.
echo  Setup failed. Scroll up for the first error, fix it and run setup.bat again.
pause
exit /b 1
