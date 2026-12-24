@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
python -m otio_bridge ui --status %*
if not defined OTIO_BRIDGE_NO_PAUSE ping -n 3 127.0.0.1 >nul
