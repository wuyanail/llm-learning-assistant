@echo off
chcp 65001 >nul
title LLM Learning Assistant - Frontend (127.0.0.1:5173)
setlocal
cd /d "%~dp0frontend"
if errorlevel 1 (
  echo [ERROR] frontend directory not found: "%~dp0frontend"
  pause
  exit /b 1
)
if not exist "node_modules\.bin\vite.cmd" (
  echo [ERROR] frontend dependencies missing. Run: cd frontend ^&^& npm.cmd install
  pause
  exit /b 1
)
call npm.cmd run dev -- --host 127.0.0.1 --port 5173
if errorlevel 1 pause
endlocal