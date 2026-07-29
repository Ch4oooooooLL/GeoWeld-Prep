@echo off
setlocal
set "ROOT=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%scripts\package_runtime.ps1" %*
exit /b %ERRORLEVEL%
