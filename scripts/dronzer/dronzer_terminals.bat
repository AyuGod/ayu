@echo off
title DRONZER Live Terminals Dual Viewer
if "%DRONZER_SSH_TARGET%"=="" (
    echo [ERROR] DRONZER_SSH_TARGET environment variable is not set ^(e.g. user@host^).
    pause
    exit /b 1
)
if "%DRONZER_SSH_PORT%"=="" set "DRONZER_SSH_PORT=8022"
echo ==============================================================
echo  Launching DRONZER Dual Terminals (Server + Tunnel) on VPS...
echo ==============================================================

where wt.exe >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    echo [OK] Opening Windows Terminal with split-pane view...
    start "" wt.exe --title "DRONZER Server (Terminal 1)" ssh -p %DRONZER_SSH_PORT% -t %DRONZER_SSH_TARGET% "tmux attach -t dronzer_server" ; split-pane -V --title "DRONZER Cloudflare Tunnel (Terminal 2)" ssh -p %DRONZER_SSH_PORT% -t %DRONZER_SSH_TARGET% "tmux attach -t dronzer_tunnel"
) else (
    echo [!] Windows Terminal not found; opening separate windows...
    start "DRONZER Server (Terminal 1)" cmd /k "ssh -p %DRONZER_SSH_PORT% -t %DRONZER_SSH_TARGET% \"tmux attach -t dronzer_server\""
    start "DRONZER Tunnel (Terminal 2)" cmd /k "ssh -p %DRONZER_SSH_PORT% -t %DRONZER_SSH_TARGET% \"tmux attach -t dronzer_tunnel\""
)
