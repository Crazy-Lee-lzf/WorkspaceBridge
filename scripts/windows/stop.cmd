@echo off
call "%~dp0_run.cmd" stop %*
exit /b %ERRORLEVEL%
