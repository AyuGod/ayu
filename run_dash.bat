@echo off
chcp 65001 >nul
title A.Y.U. Neural Holo Orb Dashboard
cd /d "%~dp0"
echo [ DASH ] Launching A.Y.U. Holo Orb Dashboard...
call .venv\Scripts\python.exe run_dash.py %*
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ FAIL ] Dashboard exited with status code %ERRORLEVEL%
    pause
)

