@echo off
REM ============================================================================
REM  install_service.bat - Register keyence-pi-bridge as a Windows service
REM
REM  Prereqs (see plans/02-ufl-interface-node-setup.md section 11):
REM    1. Python 3.12.x installed for all users (e.g. C:\Python312)
REM    2. NSSM installed and on PATH (https://nssm.cc, version 2.24+)
REM    3. Bridge source unpacked to %APP_DIR%
REM    4. From %APP_DIR%: run "%VENV_PY% -m pip install ." inside a venv so the
REM       pip-generated console-script lives at %VENV_DIR%\Scripts\keyence-pi-bridge.exe
REM    5. .env populated at %APP_DIR%\.env (NSSM AppDirectory ensures it loads)
REM
REM  Run this script from an *elevated* cmd prompt.
REM ============================================================================

REM ---- Edit these four for your install ----
set SERVICE_NAME=KeyencePIBridge
set APP_DIR=C:\Apps\keyence-pi-bridge
set VENV_DIR=%APP_DIR%\.venv
set BRIDGE_EXE=%VENV_DIR%\Scripts\keyence-pi-bridge.exe
REM ------------------------------------------

set LOG_DIR=%APP_DIR%\logs

if not exist "%BRIDGE_EXE%" (
    echo ERROR: %BRIDGE_EXE% not found. Did you run "pip install ." inside the venv?
    exit /b 1
)

if not exist "%APP_DIR%\.env" (
    echo ERROR: %APP_DIR%\.env not found. Copy .env.example and fill it in first.
    exit /b 1
)

if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"

REM --- Register the service ---
nssm install %SERVICE_NAME% "%BRIDGE_EXE%"
if errorlevel 1 (
    echo NSSM install failed. If the service already exists, run:
    echo     nssm remove %SERVICE_NAME% confirm
    exit /b 1
)

nssm set %SERVICE_NAME% AppDirectory "%APP_DIR%"
nssm set %SERVICE_NAME% Description "Keyence IL-series laser -> AVEVA PI (UFL) bridge"
nssm set %SERVICE_NAME% Start SERVICE_AUTO_START

REM --- Logs (rotated at 10 MB by NSSM itself) ---
nssm set %SERVICE_NAME% AppStdout "%LOG_DIR%\bridge.out.log"
nssm set %SERVICE_NAME% AppStderr "%LOG_DIR%\bridge.err.log"
nssm set %SERVICE_NAME% AppRotateFiles 1
nssm set %SERVICE_NAME% AppRotateOnline 1
nssm set %SERVICE_NAME% AppRotateBytes 10485760

REM --- Graceful stop ---
REM Send Ctrl+C and wait 10 s for the bridge's SIGINT handler to flush + rename
REM the in-progress .csv.tmp (plans/01-bridge-csv-refactor.md section 3).
REM Skip the WM_CLOSE (2) and TerminateThread (4) stages -- mask 6 = 2|4. NSSM
REM falls through to TerminateProcess automatically if Ctrl+C times out.
nssm set %SERVICE_NAME% AppStopMethodSkip 6
nssm set %SERVICE_NAME% AppStopMethodConsole 10000

REM --- Restart on crash with 5 s delay ---
nssm set %SERVICE_NAME% AppExit Default Restart
nssm set %SERVICE_NAME% AppRestartDelay 5000

echo.
echo Service "%SERVICE_NAME%" installed.
echo   Start:  net start %SERVICE_NAME%
echo   Stop:   net stop  %SERVICE_NAME%
echo   Logs:   %LOG_DIR%
echo   Remove: nssm remove %SERVICE_NAME% confirm
