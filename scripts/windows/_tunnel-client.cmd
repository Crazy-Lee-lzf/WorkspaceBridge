@echo off
setlocal

cd /d "%~dp0\..\.."
set "PROJECT_ROOT=%CD%"
set "TUNNEL_CONFIG=%PROJECT_ROOT%\config\tunnel-client.local.yaml"
set "TUNNEL_CLIENT_EXE=%PROJECT_ROOT%\tools\tunnel-client.exe"

if not exist "%TUNNEL_CLIENT_EXE%" (
  where tunnel-client.exe >nul 2>&1
  if errorlevel 1 (
    echo [ERROR] tunnel-client.exe was not found.
    echo Place it at: %PROJECT_ROOT%\tools\tunnel-client.exe
    echo Or add tunnel-client.exe to PATH.
    exit /b 2
  )
  set "TUNNEL_CLIENT_EXE=tunnel-client.exe"
)

if not exist "%TUNNEL_CONFIG%" (
  echo [ERROR] Missing configuration: %TUNNEL_CONFIG%
  echo Copy config\tunnel-client.example.yaml and edit the tunnel_id.
  exit /b 3
)

findstr /c:"tunnel_REPLACE_WITH_YOUR_ID" "%TUNNEL_CONFIG%" >nul 2>&1
if not errorlevel 1 (
  echo [ERROR] Fill control_plane.tunnel_id in:
  echo         %TUNNEL_CONFIG%
  exit /b 4
)

if not defined CONTROL_PLANE_API_KEY (
  echo [ERROR] CONTROL_PLANE_API_KEY is not set.
  echo Create a Runtime API key, then set it before running this script:
  echo   set "CONTROL_PLANE_API_KEY=sk-..."
  exit /b 5
)

curl.exe -fsS http://127.0.0.1:27677/healthz >nul 2>&1
if errorlevel 1 (
  echo [ERROR] WorkspaceBridge is not healthy at http://127.0.0.1:27677/healthz
  echo Start it with scripts\windows\start.cmd first.
  exit /b 6
)

if /i "%~1"=="doctor" (
  "%TUNNEL_CLIENT_EXE%" doctor --config "%TUNNEL_CONFIG%" --explain
  set "ACTION_EXIT=%ERRORLEVEL%"
  exit /b %ACTION_EXIT%
)

if /i "%~1"=="run" (
  "%TUNNEL_CLIENT_EXE%" run --config "%TUNNEL_CONFIG%"
  set "ACTION_EXIT=%ERRORLEVEL%"
  exit /b %ACTION_EXIT%
)

echo [ERROR] Unsupported action: %~1
exit /b 7
