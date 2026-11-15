@echo off
cd /d "%~dp0"
py -3 dashboard.py --open-browser
if errorlevel 1 pause
