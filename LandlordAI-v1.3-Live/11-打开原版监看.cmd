@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
python -B live\extend.py watch
if errorlevel 1 pause
