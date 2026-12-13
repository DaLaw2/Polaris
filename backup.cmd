@echo off
setlocal
cd /d "%~dp0"
if "%~1"=="" (echo usage: backup.cmd ^<label^>    e.g. backup.cmd pre-temp-intake & exit /b 2)
for /f %%t in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmmss"') do set "TS=%%t"
podman exec -i polaris-pg bash -s -- "%~1" "%TS%" < backup.sh
if errorlevel 1 (echo [!!] backup failed & exit /b 1)
exit /b 0
