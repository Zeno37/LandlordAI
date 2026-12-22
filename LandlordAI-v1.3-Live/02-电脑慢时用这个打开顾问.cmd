@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set LBAL11_BUDGET=1
if exist "live\companion.pyw" goto found
echo.
echo 没有找到 live\companion.pyw。请先把压缩包"全部解压"出来，再双击解压出来的文件夹里的这个文件。
echo.
pause
exit /b 1
:found
where pythonw.exe >nul 2>nul
if not errorlevel 1 goto pythonw
where pyw.exe >nul 2>nul
if not errorlevel 1 goto pyw
echo.
echo 没有找到 Python，手玩顾问需要它才能运行。
echo 请先到 https://www.python.org/downloads/ 下载安装 Python 3
echo （安装界面里有 "Add python.exe to PATH" 的话请勾上），装好后再双击本文件。
echo 详见本文件夹里的 00-先看这里.txt
echo.
pause
exit /b 1
:pythonw
start "" pythonw.exe -B "live\companion.pyw"
exit /b 0
:pyw
start "" pyw.exe -B "live\companion.pyw"
exit /b 0
