@echo off
setlocal
call "%~dp0play.cmd" %*
exit /b %errorlevel%
