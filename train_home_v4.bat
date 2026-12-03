@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run run.bat once first to install dependencies.
  exit /b 1
)
if not "%~1"=="" (
  ".venv\Scripts\python.exe" -u home_credit_v4.py --csv "%~1"
) else (
  ".venv\Scripts\python.exe" -u home_credit_v4.py
)
if errorlevel 1 exit /b 1
echo Training and validation completed. Restart the local application to load the new model.
