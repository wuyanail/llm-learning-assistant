@echo off
chcp 65001 >nul
title LLM 学习助手 - 后端 (端口 8000)
cd /d "%~dp0backend"
rem --restart: 若 8000 端口上是本项目旧后端，会自动结束旧实例再启动，避免端口占用报错
"..\.venv\Scripts\python.exe" run.py --restart
if errorlevel 1 pause
