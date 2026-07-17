@echo off
setlocal

echo WorkspaceBridge:
curl.exe -fsS http://127.0.0.1:27677/healthz
if errorlevel 1 (
  echo [OFFLINE] http://127.0.0.1:27677/healthz
) else (
  echo.
)

echo Tunnel Client health:
curl.exe -fsS http://127.0.0.1:27690/healthz
if errorlevel 1 (
  echo [OFFLINE] http://127.0.0.1:27690/healthz
) else (
  echo.
)

echo Tunnel Client readiness:
curl.exe -fsS http://127.0.0.1:27690/readyz
if errorlevel 1 (
  echo [NOT READY] http://127.0.0.1:27690/readyz
) else (
  echo.
)
