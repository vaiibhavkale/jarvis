@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"
echo.
echo  Building the Jarvis installer
echo  =============================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo  Run setup.bat first: the build uses the same Python environment.
    pause
    exit /b 1
)
set "PY=.venv\Scripts\python.exe"

echo  [1/4] Running the tests ...
"%PY%" -m pytest -q tests || goto :fail

echo  [2/4] Installing the packager ...
"%PY%" -m pip install --quiet -r requirements.txt || goto :fail
"%PY%" -m pip install --quiet --upgrade pyinstaller || goto :fail

echo  [3/4] Building Jarvis.exe ^(a few minutes^) ...
if exist "build" rmdir /s /q "build"
if exist "dist\Jarvis" rmdir /s /q "dist\Jarvis"
"%PY%" -m PyInstaller packaging\jarvis.spec --noconfirm --distpath dist --workpath build || goto :fail
if not exist "dist\Jarvis\Jarvis.exe" goto :fail

echo  [4/4] Building the installer ...
set "ISCC="
for %%P in ("%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe" "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe") do (
    if not defined ISCC if exist %%P set "ISCC=%%~P"
)
if not defined ISCC (
    echo        Inno Setup not found. Installing it with winget ...
    winget install --id JRSoftware.InnoSetup -e --silent --accept-package-agreements --accept-source-agreements
    for %%P in ("%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe" "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe") do (
        if not defined ISCC if exist %%P set "ISCC=%%~P"
    )
)
if not defined ISCC (
    echo.
    echo  Inno Setup could not be installed automatically.
    echo  Jarvis.exe itself is ready in  dist\Jarvis\  ^(you can zip and share that folder^).
    echo  For a single setup file, install Inno Setup from https://jrsoftware.org/isdl.php
    echo  and run build-installer.bat again.
    pause
    exit /b 0
)
"%PY%" -c "import jarvis; print(jarvis.__version__)" > build\version.txt
set "VERSION="
set /p VERSION=<build\version.txt
if not defined VERSION set "VERSION=0.0.0"
echo        Version %VERSION%
"%ISCC%" /Qp /DAppVersion=%VERSION% packaging\installer.iss || goto :fail

echo.
echo  Done:  dist\JarvisSetup-%VERSION%.exe
echo  Share that one file. It installs without administrator rights.
echo.
pause
exit /b 0

:fail
echo.
echo  Build failed. Scroll up for the first error.
pause
exit /b 1
