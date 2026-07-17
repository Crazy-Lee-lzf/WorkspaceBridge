@echo off
call "%~dp0_tunnel-client.cmd" doctor
set "ACTION_EXIT=%ERRORLEVEL%"
exit /b %ACTION_EXIT%
