@echo off
setlocal
title CareerPilot - keep this window open
set "PROGRAM=%LOCALAPPDATA%\CareerPilot\venv\Scripts\careerpilot.exe"

if not exist "%PROGRAM%" (
    echo.
    echo  CareerPilot is not installed yet.
    echo  Double-click "Install CareerPilot" first.
    echo.
    pause
    exit /b 1
)

"%PROGRAM%" dashboard
if errorlevel 1 (
    echo.
    echo  CareerPilot could not start. If it says that the port is not available, it is
    echo  probably running already: open http://127.0.0.1:8501 in your browser.
    echo.
    pause
    exit /b 1
)
