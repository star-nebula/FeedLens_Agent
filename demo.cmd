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

"%PY%" "%~dp0scripts\demo_feedlens.py"
exit /b %ERRORLEVEL%
