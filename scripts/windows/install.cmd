@echo off
setlocal EnableExtensions EnableDelayedExpansion
if not defined SystemDrive set "SystemDrive=C:"
if not defined SystemRoot set "SystemRoot=%SystemDrive%\Windows"
if not defined WINDIR set "WINDIR=%SystemRoot%"
if not defined ProgramData set "ProgramData=%SystemDrive%\ProgramData"
if not defined USERPROFILE set "USERPROFILE=%SystemDrive%\Users\%USERNAME%"
if not defined LOCALAPPDATA set "LOCALAPPDATA=%USERPROFILE%\AppData\Local"
if not defined APPDATA set "APPDATA=%USERPROFILE%\AppData\Roaming"
if not defined TEMP set "TEMP=%LOCALAPPDATA%\Temp"
set "ROOT=%~dp0\..\.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
set "INSTALL_MODE=runtime"
if /i "%~1"=="--dev" set "INSTALL_MODE=dev"
set "RESULT=0"
pushd "%ROOT%"
set "PYTHON=%ROOT%\.venv\Scripts\python.exe"
if exist "%PYTHON%" (
    "%PYTHON%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
    if not errorlevel 1 "%PYTHON%" -m pip --version >nul 2>nul
    if errorlevel 1 (
        echo Existing virtual environment uses an unsupported or broken Python. Recreating it.
        rmdir /s /q .venv
    )
)
if not exist "%PYTHON%" (
    set "BOOTSTRAP_EXE="
    set "BOOTSTRAP_ARGS="
    if defined WORKSPACEBRIDGE_PYTHON (
        set "CANDIDATE_EXE=%WORKSPACEBRIDGE_PYTHON%"
        set "CANDIDATE_ARGS="
        call :try_python_candidate
        if not defined BOOTSTRAP_EXE (
            echo WORKSPACEBRIDGE_PYTHON is not a usable Python 3.11+ interpreter with venv and pip.
            set "RESULT=2"
            goto :finish
        )
    )
    if not defined BOOTSTRAP_EXE (
        where python >nul 2>nul
        if not errorlevel 1 (
            set "CANDIDATE_EXE=python"
            set "CANDIDATE_ARGS="
            call :try_python_candidate
        )
    )
    if not defined BOOTSTRAP_EXE (
        where py >nul 2>nul
        if not errorlevel 1 (
            set "CANDIDATE_EXE=py"
            set "CANDIDATE_ARGS=-3.12"
            call :try_python_candidate
        )
    )
    if not defined BOOTSTRAP_EXE (
        where py >nul 2>nul
        if not errorlevel 1 (
            set "CANDIDATE_EXE=py"
            set "CANDIDATE_ARGS=-3.11"
            call :try_python_candidate
        )
    )
    if not defined BOOTSTRAP_EXE (
        echo A usable Python 3.11 or newer with venv and pip was not found.
        echo Install Python from python.org or set WORKSPACEBRIDGE_PYTHON to a valid python.exe.
        set "RESULT=2"
        goto :finish
    )
    "!BOOTSTRAP_EXE!" !BOOTSTRAP_ARGS! -m venv .venv
    if errorlevel 1 goto :failed
)
"%PYTHON%" -m pip install --upgrade pip
if errorlevel 1 goto :failed
if /i "%INSTALL_MODE%"=="dev" (
    "%PYTHON%" -m pip install -e ".[dev]"
) else (
    "%PYTHON%" -m pip install .
)
if errorlevel 1 goto :failed
if not exist "config\workspace-bridge.toml" (
    if not exist "config\workspace-bridge.example.toml" (
        echo Missing config\workspace-bridge.example.toml.
        goto :failed
    )
    copy /y "config\workspace-bridge.example.toml" "config\workspace-bridge.toml" >nul
    if errorlevel 1 goto :failed
    echo Created safe local config: config\workspace-bridge.toml
)
call "%~dp0doctor.cmd"
set "RESULT=%ERRORLEVEL%"
goto :finish
:try_python_candidate
set "CHECK_VENV=%TEMP%\workspace-bridge-python-check-%RANDOM%-%RANDOM%"
"%CANDIDATE_EXE%" %CANDIDATE_ARGS% -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) and sys.prefix == sys.base_prefix else 1)" >nul 2>nul
if errorlevel 1 goto :candidate_done
"%CANDIDATE_EXE%" %CANDIDATE_ARGS% -m venv "%CHECK_VENV%" >nul 2>nul
if errorlevel 1 goto :candidate_cleanup
"%CHECK_VENV%\Scripts\python.exe" -m pip --version >nul 2>nul
if errorlevel 1 goto :candidate_cleanup
set "BOOTSTRAP_EXE=%CANDIDATE_EXE%"
set "BOOTSTRAP_ARGS=%CANDIDATE_ARGS%"
:candidate_cleanup
if exist "%CHECK_VENV%" rmdir /s /q "%CHECK_VENV%"
:candidate_done
exit /b 0
:failed
echo WorkspaceBridge installation failed.
set "RESULT=1"
:finish
popd
exit /b %RESULT%
