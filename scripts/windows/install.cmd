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
pushd "%ROOT%"

set "BOOTSTRAP_PYTHON="
where python >nul 2>nul
if not errorlevel 1 (
    python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
    if not errorlevel 1 set "BOOTSTRAP_PYTHON=python"
)
if not defined BOOTSTRAP_PYTHON (
    where py >nul 2>nul
    if not errorlevel 1 (
        py -3.12 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
        if not errorlevel 1 set "BOOTSTRAP_PYTHON=py -3.12"
    )
)
if not defined BOOTSTRAP_PYTHON (
    echo Python 3.11 or newer was not found.
    popd
    exit /b 2
)

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
    if errorlevel 1 (
        echo Existing virtual environment uses an unsupported Python version. Recreating it.
        rmdir /s /q .venv
    )
)

if not exist ".venv\Scripts\python.exe" (
    %BOOTSTRAP_PYTHON% -m venv .venv
    if errorlevel 1 goto :failed
)

".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto :failed
".venv\Scripts\python.exe" -m pip install -e ".[dev]"
if errorlevel 1 goto :failed

call "%~dp0doctor.cmd"
set "RESULT=%ERRORLEVEL%"
popd
exit /b %RESULT%

:failed
echo WorkspaceBridge installation failed.
popd
exit /b 1
