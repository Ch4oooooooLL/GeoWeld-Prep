@echo off
setlocal
set "ROOT=%~dp0"
set "PYTHON=%ROOT%runtime\python\python.exe"
if not exist "%PYTHON%" (
  echo [GeoWeld Prep] Portable runtime is missing.
  exit /b 1
)
set "PYTHONPATH=%ROOT%src"
"%PYTHON%" -m pytest %*

