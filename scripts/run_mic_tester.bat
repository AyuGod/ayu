@echo off
chcp 65001 >nul
title Gemini Live Interactive Voice Studio
cd /d "%~dp0\.."
echo [ STUDIO ] Starting Gemini Live Voice Studio...
call .venv\Scripts\python.exe scripts\live_mic_tester.py %*
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ FAIL ] An error occurred running the application.
    pause
)
