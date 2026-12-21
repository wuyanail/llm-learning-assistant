@echo off
chcp 65001 >nul
title LLM 学习助手 - 后端 (端口 8000)
cd /d "%~dp0backend"
"..\.venv\Scripts\python.exe" run.py
pause
