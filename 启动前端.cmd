@echo off
chcp 65001 >nul
title LLM 学习助手 - 前端 (端口 5173)
cd /d "%~dp0frontend"
npm.cmd run dev
pause
