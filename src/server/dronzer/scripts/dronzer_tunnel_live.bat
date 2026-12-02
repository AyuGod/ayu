@echo off
title DRONZER Terminal 2 - Tunnel Live Stream
if "%DRONZER_SSH_TARGET%"=="" (
    echo [ERROR] DRONZER_SSH_TARGET environment variable is not set ^(e.g. user@host^).
    pause
    exit /b 1
)
if "%DRONZER_SSH_PORT%"=="" set "DRONZER_SSH_PORT=8022"
echo Connecting to Terminal 2 (dronzer_tunnel)...
echo [Hint] Press Ctrl+B then D to detach cleanly without stopping the tunnel.
ssh -p %DRONZER_SSH_PORT% -t %DRONZER_SSH_TARGET% "tmux attach -t dronzer_tunnel"
pause
