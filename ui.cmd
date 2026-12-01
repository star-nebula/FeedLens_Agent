@echo off
setlocal
chcp 65001 >nul
set "FEEDLENS_OFFLINE=1"
REM Offline demo UI: deterministic LLM provider, no API key needed.
cd /d "%~dp0"

set "PY=python"
if exist "%~dp0.venv-demo\Scripts\python.exe" set "PY=%~dp0.venv-demo\Scripts\python.exe"

REM Fail loud when streamlit is missing, instead of exiting silently.
"%PY%" -c "import streamlit" >nul 2>&1
if errorlevel 1 goto missing_deps

REM Idempotent DB bootstrap: data\*.db is gitignored, a fresh clone has no database.
"%PY%" "%~dp0utils\db_bootstrap.py" >nul
if errorlevel 1 goto db_failed

"%PY%" -m streamlit run app.py --server.port 8501 --server.headless true
exit /b %ERRORLEVEL%

:db_failed
echo [ui] database bootstrap failed: "%PY%" utils\db_bootstrap.py
exit /b 1

:missing_deps
echo [ui] streamlit not found in: %PY%
echo [ui] install deps first:  "%PY%" -m pip install -r requirements.txt
exit /b 2
