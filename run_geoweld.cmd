@echo off
setlocal
set "ROOT=%~dp0"
set "PYTHON=%ROOT%runtime\python\python.exe"
if not exist "%PYTHON%" (
  echo [GeoWeld Prep] Portable runtime is missing.
  echo Run scripts\setup_portable.ps1 first.
  exit /b 1
)
set "GEOWELD_SOURCE=%ROOT%src"
"%PYTHON%" "%ROOT%geoweld_launcher.py" %*

