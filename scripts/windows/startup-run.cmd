@echo off
setlocal
set "ROOT=%~dp0\..\.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
set "LOG_DIR=%ROOT%\data\logs"
set "LOG_FILE=%LOG_DIR%\startup.log"
if not exist "%LOG_DIR%" mkdir "%LOG_DIR%" >nul 2>nul
echo [%date% %time%] Startup task invoked.>>"%LOG_FILE%"
timeout /t 15 /nobreak >nul
call "%~dp0start.cmd" >>"%LOG_FILE%" 2>&1
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" (
    echo [%date% %time%] Startup failed with exit code %RESULT%.>>"%LOG_FILE%"
    exit /b %RESULT%
)
call "%~dp0health.cmd" >>"%LOG_FILE%" 2>&1
set "RESULT=%ERRORLEVEL%"
echo [%date% %time%] Startup task completed with exit code %RESULT%.>>"%LOG_FILE%"
exit /b %RESULT%
