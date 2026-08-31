@echo off
REM ============================================================================
REM  build_offline_bundle.bat - Assemble the air-gapped install bundle.
REM
REM  Run on a CONNECTED machine that has Python 3.x and curl. Output goes to
REM  ../offline_bundle/. Re-run any time the bridge source changes -- the
REM  Python installer and NSSM are cached and skipped on subsequent runs.
REM
REM  After running, zip offline_bundle/ and copy it to the air-gapped target.
REM ============================================================================

setlocal
set REPO_ROOT=%~dp0..
set BUNDLE_DIR=%REPO_ROOT%\offline_bundle
set PY_VER=3.12.8
set PY_INSTALLER=python-%PY_VER%-amd64.exe
set NSSM_VER=2.24

if not exist "%BUNDLE_DIR%" mkdir "%BUNDLE_DIR%"
if not exist "%BUNDLE_DIR%\wheels" mkdir "%BUNDLE_DIR%\wheels"

REM --- Download Python installer (skip if cached) ---
if not exist "%BUNDLE_DIR%\%PY_INSTALLER%" (
    echo Downloading Python %PY_VER% ...
    curl -L -o "%BUNDLE_DIR%\%PY_INSTALLER%" "https://www.python.org/ftp/python/%PY_VER%/%PY_INSTALLER%"
    if errorlevel 1 (echo Python download failed & exit /b 1)
) else (
    echo Python installer cached, skipping download.
)

REM --- Download and extract NSSM (skip if cached) ---
if not exist "%BUNDLE_DIR%\nssm.exe" (
    echo Downloading NSSM %NSSM_VER% ...
    curl -L -o "%BUNDLE_DIR%\nssm-%NSSM_VER%.zip" "https://nssm.cc/release/nssm-%NSSM_VER%.zip"
    if errorlevel 1 (echo NSSM download failed & exit /b 1)
    powershell -NoProfile -Command "Expand-Archive -Path '%BUNDLE_DIR%\nssm-%NSSM_VER%.zip' -DestinationPath '%BUNDLE_DIR%' -Force"
    move /Y "%BUNDLE_DIR%\nssm-%NSSM_VER%\win64\nssm.exe" "%BUNDLE_DIR%\nssm.exe" >nul
    rmdir /S /Q "%BUNDLE_DIR%\nssm-%NSSM_VER%"
    del "%BUNDLE_DIR%\nssm-%NSSM_VER%.zip"
) else (
    echo NSSM cached, skipping download.
)

REM --- Build wheels (always rebuild to capture current source) ---
echo Building wheels ...
del /Q "%BUNDLE_DIR%\wheels\*.whl" 2>nul
pushd "%REPO_ROOT%"
python -m pip wheel . -w "%BUNDLE_DIR%\wheels"
if errorlevel 1 (popd & echo Wheel build failed & exit /b 1)
popd

REM --- Copy source + scripts + runbook ---
echo Copying source and install scripts ...
xcopy /E /I /Y /Q "%REPO_ROOT%\src" "%BUNDLE_DIR%\src" >nul
copy /Y "%REPO_ROOT%\pyproject.toml" "%BUNDLE_DIR%\pyproject.toml" >nul
copy /Y "%REPO_ROOT%\.env.example" "%BUNDLE_DIR%\.env.example" >nul
copy /Y "%REPO_ROOT%\samples\bootstrap.bat" "%BUNDLE_DIR%\bootstrap.bat" >nul
copy /Y "%REPO_ROOT%\samples\install_service.bat" "%BUNDLE_DIR%\install_service.bat" >nul
copy /Y "%REPO_ROOT%\samples\README_OFFLINE.md" "%BUNDLE_DIR%\README_OFFLINE.md" >nul

echo.
echo ============================================================================
echo  Bundle built at: %BUNDLE_DIR%
echo ============================================================================
echo  Contents:
dir /B "%BUNDLE_DIR%"
echo ============================================================================
echo  Zip the directory and copy it to the air-gapped server.
endlocal
