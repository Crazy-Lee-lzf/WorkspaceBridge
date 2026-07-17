@echo off
call "%~dp0_run.cmd" status %*
exit /b %ERRORLEVEL%
