@echo off
setlocal
cd /d "%~dp0.."
set PYTHONUTF8=1
".venv\Scripts\python.exe" tools\story_studio\migrate.py
if errorlevel 1 pause
