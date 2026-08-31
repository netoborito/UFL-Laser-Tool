@echo off
REM ============================================================================
REM  bootstrap.bat - Set up the bridge venv from local wheels (offline-safe).
REM
REM  Run this from the directory where the offline bundle was extracted
REM  (typically C:\Apps\keyence-pi-bridge). Assumes Python 3.12 is on PATH.
REM  Run from an elevated cmd prompt.
REM
REM  After this completes, run install_service.bat to register the service.
REM ============================================================================

setlocal
cd /d "%~dp0"

if not exist pyproject.toml (
    echo ERROR: pyproject.toml not found in %CD%.
    echo This script must be run from the bundle root.
    exit /b 1
)

if not exist wheels (
    echo ERROR: wheels\ directory missing -- bundle is incomplete.
    exit /b 1
)

python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: python not on PATH. Install Python 3.12 first ^(python-3.12.8-amd64.exe^).
    exit /b 1
)

echo Creating virtual environment at .venv ...
python -m venv .venv
if errorlevel 1 (
    echo Venv creation failed.
    exit /b 1
)

echo Installing bridge from local wheels ^(no network access required^) ...
.venv\Scripts\python.exe -m pip install --no-index --find-links wheels keyence-pi-bridge
if errorlevel 1 (
    echo pip install failed.
    exit /b 1
)

if not exist .env (
    echo Copying .env.example -^> .env  ^(EDIT THIS BEFORE STARTING THE SERVICE^)
    copy /Y .env.example .env >nul
)

echo.
echo ============================================================================
echo  Bootstrap complete.
echo ============================================================================
echo  Next steps:
echo    1. Edit .env  -- set CSV_OUTPUT_DIR, PI_SERVER, GW{n}_HOST, tag names.
echo    2. Place nssm.exe on PATH:  copy nssm.exe C:\Windows\System32\
echo    3. Run install_service.bat from elevated cmd.
echo ============================================================================
endlocal
