@echo off
title DRONZER Terminal 1 - Server Live Stream
if "%DRONZER_SSH_TARGET%"=="" (
    echo [ERROR] DRONZER_SSH_TARGET environment variable is not set ^(e.g. user@host^).
    pause
    exit /b 1
)
if "%DRONZER_SSH_PORT%"=="" set "DRONZER_SSH_PORT=8022"
echo Connecting to Terminal 1 (dronzer_server)...
echo [Hint] Press Ctrl+B then D to detach cleanly without stopping the server.
ssh -p %DRONZER_SSH_PORT% -t %DRONZER_SSH_TARGET% "tmux attach -t dronzer_server"
pause
