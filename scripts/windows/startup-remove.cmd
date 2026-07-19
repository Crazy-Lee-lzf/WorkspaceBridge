@echo off
setlocal
set "TASK_NAME=WorkspaceBridge"
set "WB_TASK_NAME=%TASK_NAME%"
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$task=Get-ScheduledTask -TaskName $env:WB_TASK_NAME -ErrorAction SilentlyContinue; if ($null -eq $task) { exit 3 }; Unregister-ScheduledTask -TaskName $env:WB_TASK_NAME -Confirm:$false"
set "RESULT=%ERRORLEVEL%"
if "%RESULT%"=="3" (
    echo WorkspaceBridge startup task is not installed.
    exit /b 0
)
if not "%RESULT%"=="0" (
    echo Failed to remove the WorkspaceBridge startup task.
    exit /b %RESULT%
)
echo WorkspaceBridge startup task removed.
exit /b 0
