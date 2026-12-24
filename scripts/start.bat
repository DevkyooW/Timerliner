@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0\.."
where python >nul 2>nul
if errorlevel 1 (
  echo [Timerliner] 未找到 python，请先安装 Python 3.9+ 并加入 PATH
  if not defined TIMERLINER_NO_PAUSE pause
  exit /b 1
)
python launcher.py ui --detach %*
if errorlevel 1 (
  echo [Timerliner] 启动失败，请查看上方提示
  if not defined TIMERLINER_NO_PAUSE pause
  exit /b 1
)
if not defined TIMERLINER_NO_PAUSE ping -n 3 127.0.0.1 >nul
exit /b 0
