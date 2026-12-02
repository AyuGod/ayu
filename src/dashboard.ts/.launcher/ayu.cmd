@echo off
setlocal
set "LAUNCHER_DIR=%~dp0"
for %%I in ("%LAUNCHER_DIR%..\..\..") do set "AYU_ROOT=%%~fI"

where pwsh >nul 2>nul
if %errorlevel% equ 0 (
    pwsh -ExecutionPolicy Bypass -File "%LAUNCHER_DIR%ayu.ps1" -ProjectRoot "%AYU_ROOT%" -SetupOnly %*
) else (
    powershell -ExecutionPolicy Bypass -File "%LAUNCHER_DIR%ayu.ps1" -ProjectRoot "%AYU_ROOT%" -SetupOnly %*
)
if %errorlevel% neq 0 (
    endlocal
    exit /b %errorlevel%
)

set "NO_WT=0"
for %%a in (%*) do (
    if /i "%%a"=="-NoWt" set "NO_WT=1"
    if /i "%%a"=="--no-wt" set "NO_WT=1"
)

if "%NO_WT%"=="0" (
    where wt.exe >nul 2>nul
    if %errorlevel% equ 0 (
        start "" wt.exe -w AYU-DTS -d "%AYU_ROOT%" --title AYU-Holo-Orb --tabColor "#00E5FF" cmd.exe /k "%AYU_ROOT%\.venv\Scripts\python.exe" "%AYU_ROOT%\run_dts.py"
        endlocal
        exit /b 0
    )
)

start "AYU-Holo-Orb" /D "%AYU_ROOT%" "%AYU_ROOT%\.venv\Scripts\python.exe" "%AYU_ROOT%\run_dts.py"
endlocal
exit /b 0
