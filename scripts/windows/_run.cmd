@echo off
setlocal
if not defined SystemDrive set "SystemDrive=C:"
if not defined SystemRoot set "SystemRoot=%SystemDrive%\Windows"
if not defined WINDIR set "WINDIR=%SystemRoot%"
if not defined ProgramData set "ProgramData=%SystemDrive%\ProgramData"
if not defined USERPROFILE set "USERPROFILE=%SystemDrive%\Users\%USERNAME%"
if not defined LOCALAPPDATA set "LOCALAPPDATA=%USERPROFILE%\AppData\Local"
if not defined APPDATA set "APPDATA=%USERPROFILE%\AppData\Roaming"
set "ROOT=%~dp0\..\.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
set "PYTHON=%ROOT%\.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
    echo WorkspaceBridge is not installed. Run scripts\windows\install.cmd first.
    exit /b 2
)
"%PYTHON%" -m workspace_bridge.cli --config "%ROOT%\config\workspace-bridge.toml" %*
exit /b %ERRORLEVEL%
