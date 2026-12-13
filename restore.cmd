@echo off
setlocal
cd /d "%~dp0"
set "BACKUP_DIR=%CD%\data\backups"
for /f "usebackq tokens=1,* delims==" %%a in (".env") do if "%%a"=="POLARIS_BACKUP_DIR" set "BACKUP_DIR=%%b"
for /f %%t in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmmss"') do set "TS=%%t"
for /f "tokens=*" %%i in ('wslc inspect -f json polaris-pg ^| powershell -NoProfile -Command "($input | ConvertFrom-Json)[0].Image"') do set "IMAGE=%%i"
echo Restore the database from the newest base backup in %BACKUP_DIR%\base
if "%~1"=="" (echo replaying every archived WAL) else (echo stopping at %~1)
echo The API must be stopped first (stop.cmd). The current data is saved to pre-restore_%TS%.tar.zst.
choice /m "Continue"
if errorlevel 2 exit /b 1
wslc exec polaris-pg psql -U postgres -Atqc "SELECT pg_switch_wal()" >nul 2>&1
wslc stop polaris-pg || exit /b 1
wslc run --rm -i -v polaris_pgdata:/var/lib/postgresql/data -v "%BACKUP_DIR%:/backup" ^
    --entrypoint bash %IMAGE% -s -- "%TS%" "%~1" < restore.sh
if errorlevel 1 (echo [!!] restore failed; the old data is in pre-restore_%TS%.tar.zst & exit /b 1)
wslc start polaris-pg
exit /b %errorlevel%
