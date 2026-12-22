@echo off
chcp 65001 >nul
title LLM Learning Assistant - Frontend (127.0.0.1:5173)
setlocal EnableExtensions
if not exist "%~dp0frontend\package.json" (
  echo [ERROR] frontend\package.json not found next to this script.
  pause
  exit /b 1
)
where npm.cmd >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Node.js / npm not found. Please install Node.js 20+ including npm, and make sure npm.cmd is in PATH.
  echo         After installing, open a new terminal or double-click this script again.
  pause
  exit /b 1
)
cd /d "%~dp0frontend"
if errorlevel 1 (
  echo [ERROR] frontend directory not found: "%~dp0frontend"
  pause
  exit /b 1
)
if not exist "node_modules\.bin\vite.cmd" (
  echo [首次运行] node_modules not found. Installing frontend dependencies - needs network, first run only...
  if exist "package-lock.json" (
    call npm.cmd ci --no-audit --no-fund
  ) else (
    call npm.cmd install --no-audit --no-fund
  )
  if errorlevel 1 (
    echo [ERROR] Frontend dependency installation failed. Check network/proxy or run manually: cd frontend ^&^& npm.cmd install
    pause
    exit /b 1
  )
)
call npm.cmd run dev -- --host 127.0.0.1 --port 5173
if errorlevel 1 pause
endlocal
