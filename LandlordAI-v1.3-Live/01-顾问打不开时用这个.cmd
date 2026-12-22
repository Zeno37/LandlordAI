@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
echo 用带黑窗口的方式启动手玩顾问。出错的话，错误信息会显示在这里。
echo.
if exist "live\companion.pyw" goto found
echo 没有找到 live\companion.pyw。请先把压缩包"全部解压"出来，再双击解压出来的文件夹里的这个文件。
goto done
:found
set "PYW="
for /f "delims=" %%p in ('where pythonw.exe 2^>nul') do if not defined PYW set "PYW=%%p"
if not defined PYW goto trypy
set "PY=%PYW:~0,-5%.exe"
goto run
:trypy
where py.exe >nul 2>nul
if errorlevel 1 goto nopython
set "PY=py.exe"
:run
"%PY%" --version
"%PY%" -B "live\companion.pyw"
goto done
:nopython
echo 没有找到 Python。请先安装 Python 3，见本文件夹里的 00-先看这里.txt
:done
echo.
echo 顾问已经关闭或没能启动。需要求助的话，把这个窗口截图发给把文件给你的人。
pause
