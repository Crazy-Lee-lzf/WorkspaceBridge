@echo off
call "%~dp0_run.cmd" doctor %*
exit /b %ERRORLEVEL%
