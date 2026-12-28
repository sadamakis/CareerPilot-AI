@echo off
setlocal
title Install CareerPilot
rem Installs or updates CareerPilot for the current Windows user.
rem It changes no Windows settings, needs no administrator, and downloads only what
rem pyproject.toml lists. Your data in %LOCALAPPDATA%\CareerPilot\prod is not touched.

set "HERE=%~dp0"
set "HOME_DIR=%LOCALAPPDATA%\CareerPilot"
set "PY=%HOME_DIR%\venv\Scripts\python.exe"

echo.
echo  CareerPilot
echo  -----------
echo  This installs CareerPilot for you, or updates it. It takes a few minutes.
echo  On a work computer, ask your IT department first.
echo.

if not exist "%HERE%pyproject.toml" (
    echo  PROBLEM: This file must stay inside the CareerPilot folder.
    echo  If you opened a .zip file, right-click it, choose "Extract All", and start
    echo  the file in the new folder.
    goto :failed
)

if exist "%PY%" goto :install

set "FOUND="
for %%P in ("py -3" "python") do if not defined FOUND (
    %%~P -c "import sys; sys.exit(sys.version_info < (3, 12))" >nul 2>nul && set "FOUND=%%~P"
)
if not defined FOUND (
    echo  PROBLEM: Python 3.12 or later was not found.
    echo  Install it from https://www.python.org/downloads/ and start this file again.
    goto :failed
)

echo  Step 1 of 2: preparing a separate place for CareerPilot ...
%FOUND% -m venv "%HOME_DIR%\venv"
if errorlevel 1 (
    echo  PROBLEM: The place could not be prepared.
    goto :failed
)

:install
echo  Step 2 of 2: installing. Please wait until you see DONE ...
echo.
set "PIP_DISABLE_PIP_VERSION_CHECK=1"
"%PY%" -m pip install --upgrade "%HERE%."
if errorlevel 1 (
    echo.
    echo  PROBLEM: The installation did not finish. Your data was not changed.
    echo  Check your internet connection and try again. On a work computer, the
    echo  download may be blocked; ask your IT department.
    goto :failed
)
"%PY%" -c "import careerpilot.cli"
if errorlevel 1 (
    echo  PROBLEM: CareerPilot was installed but does not start.
    goto :failed
)

echo.
echo  DONE. To open CareerPilot, double-click "Start CareerPilot" in this folder.
echo.
pause
exit /b 0

:failed
echo.
pause
exit /b 1
