@echo off
call "%~dp0_run.cmd" logs %*
exit /b %ERRORLEVEL%
