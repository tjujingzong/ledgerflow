@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0.."
if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] Virtual environment not found. Run tools\run.bat first.
  exit /b 1
)
echo Starting LedgerFlow at http://127.0.0.1:5002
".venv\Scripts\python.exe" server.py
