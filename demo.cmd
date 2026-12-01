@echo off
setlocal
chcp 65001 >nul
set "FEEDLENS_OFFLINE=1"
REM Force the deterministic offline LLM provider so the demo never calls the network.
cd /d "%~dp0"

if exist "%~dp0.venv-demo\Scripts\python.exe" (
  set "PY=%~dp0.venv-demo\Scripts\python.exe"
) else (
  set "PY=python"
)

REM Idempotent DB bootstrap: data\*.db is gitignored, a fresh clone has no database.
"%PY%" "%~dp0utils\db_bootstrap.py" >nul
if errorlevel 1 (
  echo [demo] database bootstrap failed: "%PY%" utils\db_bootstrap.py
  exit /b 1
)

"%PY%" "%~dp0scripts\demo_feedlens.py"
exit /b %ERRORLEVEL%
