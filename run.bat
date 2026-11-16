@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
echo ==========================================
echo   LedgerFlow - Local verification launcher
echo ==========================================
where python >nul 2>nul
if errorlevel 1 goto no_python
if not exist ".venv\Scripts\python.exe" python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m pytest -q
if errorlevel 1 goto failed
echo.
echo Web UI: .venv\Scripts\python.exe server.py
echo LLM acceptance ^(reads .env^): .venv\Scripts\python.exe tests\semifinal_live_acceptance.py
pause
exit /b 0
:no_python
echo [ERROR] Python 3.10+ was not found.
exit /b 1
:failed
echo [ERROR] Setup or verification failed.
exit /b 1
