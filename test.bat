@echo off
setlocal
:: Try running with PowerShell 7 (pwsh) first, fallback to Windows PowerShell (powershell)
where pwsh >nul 2>nul
if %errorlevel% equ 0 (
    pwsh -ExecutionPolicy Bypass -File "%~dp0test.ps1" %*
) else (
    powershell -ExecutionPolicy Bypass -File "%~dp0test.ps1" %*
)
endlocal