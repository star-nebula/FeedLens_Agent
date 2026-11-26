@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

if exist "%~dp0.venv-demo\Scripts\python.exe" (
  set "PY=%~dp0.venv-demo\Scripts\python.exe"
) else (
  set "PY=python"
)

"%PY%" "%~dp0scripts\demo_feedlens.py"
exit /b %ERRORLEVEL%
