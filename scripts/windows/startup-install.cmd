@echo off
setlocal
set "TASK_NAME=WorkspaceBridge"
set "ROOT=%~dp0\..\.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
set "RUNNER=%~dp0startup-run.cmd"
if not exist "%ROOT%\.venv\Scripts\python.exe" (
    echo WorkspaceBridge is not installed. Run scripts\windows\install.cmd first.
    exit /b 2
)
if not exist "%RUNNER%" (
    echo Startup runner not found: %RUNNER%
    exit /b 2
)
set "WB_TASK_NAME=%TASK_NAME%"
set "WB_STARTUP_RUNNER=%RUNNER%"
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $identity=[System.Security.Principal.WindowsIdentity]::GetCurrent().Name; $action=New-ScheduledTaskAction -Execute $env:ComSpec -Argument ('/d /c ""{0}""' -f $env:WB_STARTUP_RUNNER); $trigger=New-ScheduledTaskTrigger -AtLogOn -User $identity; $principal=New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited; $settings=New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1); Register-ScheduledTask -TaskName $env:WB_TASK_NAME -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Start WorkspaceBridge after user logon.' -Force | Out-Null"
if errorlevel 1 (
    echo Failed to install the WorkspaceBridge startup task.
    exit /b 1
)
echo WorkspaceBridge startup task installed for the current user.
call "%~dp0startup-status.cmd"
exit /b %ERRORLEVEL%
