@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0\.."
python launcher.py ui --status %*
if not defined TIMERLINER_NO_PAUSE ping -n 3 127.0.0.1 >nul
