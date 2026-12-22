@echo off
chcp 65001 >nul
title LLM Learning Assistant - Restart Backend (Port 8000)
setlocal
call "%~dp0bootstrap_backend.cmd"
if errorlevel 1 (
  pause
  exit /b 1
)
cd /d "%~dp0backend"
if errorlevel 1 (
  echo [ERROR] backend directory not found: "%~dp0backend"
  pause
  exit /b 1
)
"%~dp0.venv\Scripts\python.exe" "%~dp0backend\run.py" --restart
if errorlevel 1 pause
endlocal
