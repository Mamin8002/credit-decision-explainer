@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run run.bat once first to install dependencies.
  exit /b 1
)
if not "%~1"=="" (
  ".venv\Scripts\python.exe" home_credit.py --csv "%~1"
) else (
  ".venv\Scripts\python.exe" home_credit.py
)
if errorlevel 1 exit /b 1
echo Training and validation completed. Restart the local application to load the new model.
