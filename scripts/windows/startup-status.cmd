@echo off
setlocal
set "TASK_NAME=WorkspaceBridge"
set "WB_TASK_NAME=%TASK_NAME%"
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$task=Get-ScheduledTask -TaskName $env:WB_TASK_NAME -ErrorAction SilentlyContinue; if ($null -eq $task) { Write-Host 'WorkspaceBridge startup task is not installed.'; exit 1 }; $info=Get-ScheduledTaskInfo -TaskName $env:WB_TASK_NAME; Write-Host ('Task: ' + $task.TaskName); Write-Host ('State: ' + $task.State); Write-Host ('Last run: ' + $info.LastRunTime); Write-Host ('Last result: ' + $info.LastTaskResult); Write-Host ('Action: ' + $task.Actions[0].Execute + ' ' + $task.Actions[0].Arguments)"
exit /b %ERRORLEVEL%
