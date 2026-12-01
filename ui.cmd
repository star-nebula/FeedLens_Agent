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

REM Port check: give a human hint instead of Streamlit's raw "Port 8501 is not available".
netstat -ano | findstr /C:":8501 " | findstr /C:"LISTENING" >nul 2>&1
if not errorlevel 1 goto port_busy

"%PY%" -m streamlit run app.py --server.port 8501 --server.headless true
exit /b %ERRORLEVEL%

:port_busy
echo [ui] port 8501 is already in use.
echo [ui] use another port, e.g.:
echo [ui]   "%PY%" -m streamlit run app.py --server.port 8600 --server.headless true
echo [ui] or find and stop the process holding it: netstat -ano ^| findstr :8501
exit /b 3

:db_failed
echo [ui] database bootstrap failed: "%PY%" utils\db_bootstrap.py
exit /b 1

:missing_deps
echo [ui] streamlit not found in: %PY%
echo [ui] install deps first:  "%PY%" -m pip install -r requirements.txt
exit /b 2
