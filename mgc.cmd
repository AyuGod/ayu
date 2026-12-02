@echo off
setlocal
set "ROOT_DIR=%~dp0"
if exist "%ROOT_DIR%.venv\Scripts\python.exe" (
    "%ROOT_DIR%.venv\Scripts\python.exe" "%ROOT_DIR%mgc.py" %*
) else (
    python "%ROOT_DIR%mgc.py" %*
)
endlocal

