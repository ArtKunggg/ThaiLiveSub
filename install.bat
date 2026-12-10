@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
py -3 -m pip install -r requirements.txt
echo.
py -3 selftest.py
pause
