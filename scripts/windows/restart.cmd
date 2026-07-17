@echo off
call "%~dp0_run.cmd" restart %*
exit /b %ERRORLEVEL%
