@echo off
setlocal
call "%~dp0scripts\play.cmd" %*
exit /b %errorlevel%
