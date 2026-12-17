@echo off
chcp 65001 >nul
REM Standalone FastAPI/PWA launcher for grocery (default :8502; the port follows
REM config\webapp_config.json, the same source the tray uses). Where it listens
REM (host, HTTPS, certificate) is src\remote_bind.py's call through src.uvicorn_launch:
REM remote access is on unless that config turns it off, and the app stays on this
REM PC until a password is set.

setlocal
for %%I in ("%~dp0..") do set "SCRIPT_DIR=%%~fI\"
set "VENV_PY=%SCRIPT_DIR%.venv\Scripts\python.exe"
if not exist "%VENV_PY%" (
    echo [ERROR] .venv missing. Install dependencies first.
    exit /b 1
)

cd /d "%SCRIPT_DIR%" || exit /b 1

REM Auto-renew Tailscale cert if expiring within 30 days.
"%VENV_PY%" "%SCRIPT_DIR%scripts\gen_tailscale_cert.py" --check

REM Bind address, certificate and server come from src.uvicorn_launch, the
REM same command line the tray builds.
"%VENV_PY%" -m src.uvicorn_launch

exit /b %ERRORLEVEL%
