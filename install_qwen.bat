@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run run.bat first to install the application dependencies.
  exit /b 1
)
".venv\Scripts\python.exe" install_qwen.py
if errorlevel 1 exit /b 1
echo Qwen model and runtime installed. Income recognition will use it automatically.
