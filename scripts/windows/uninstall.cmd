@echo off
setlocal
set "ROOT=%~dp0\..\.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
if exist "%ROOT%\.venv\Scripts\python.exe" call "%~dp0stop.cmd" >nul 2>nul
call "%~dp0startup-remove.cmd" >nul 2>nul
if exist "%ROOT%\.venv" rmdir /s /q "%ROOT%\.venv"
echo WorkspaceBridge environment removed. Runtime data was preserved in "%ROOT%\data".
exit /b 0
