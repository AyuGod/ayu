@echo off
REM A.Y.U Database Inspector Launcher
set ROOT_DIR=%~dp0..\..\..\..
set VENV_PYTHON=%ROOT_DIR%\.venv\Scripts\python.exe

if exist "%VENV_PYTHON%" (
    "%VENV_PYTHON%" "%~dp0inspect_db.py" %*
) else (
    python "%~dp0inspect_db.py" %*
)
