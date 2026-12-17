@echo off
chcp 65001 >nul
title Gemini Agent Bridge
cd /d "%~dp0.."
".venv\Scripts\python.exe" -X utf8 -m bridge.runner
pause
