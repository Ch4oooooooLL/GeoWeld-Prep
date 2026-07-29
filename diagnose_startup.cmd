@echo off
setlocal
title GeoWeld Prep Startup Diagnostics
set "ROOT=%~dp0"
cd /d "%ROOT%"

echo ============================================================
echo GeoWeld Prep Startup Diagnostics
echo This window will remain open even if PowerShell or Python fails.
echo ============================================================
echo.

powershell -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%ROOT%diagnose_startup.ps1" -NoPause %*
set "DIAG_EXIT=%ERRORLEVEL%"

echo.
echo ============================================================
echo Diagnostic process exit code: %DIAG_EXIT%
echo Logs, if created, are in: %ROOT%diagnostics
echo ============================================================
echo.
pause
exit /b %DIAG_EXIT%
