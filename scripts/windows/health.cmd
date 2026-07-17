@echo off
call "%~dp0_run.cmd" health %*
exit /b %ERRORLEVEL%
