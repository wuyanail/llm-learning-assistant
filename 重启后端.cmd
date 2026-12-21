@echo off
chcp 65001 >nul
title LLM 学习助手 - 重启后端 (端口 8000)
cd /d "%~dp0backend"
rem 自动结束 8000 端口上的本项目旧后端并重新启动（不会结束其它程序）
"..\.venv\Scripts\python.exe" run.py --restart
if errorlevel 1 pause
