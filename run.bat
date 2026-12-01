@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -c "import flask, shap, pandas, sklearn, langgraph, requests, xlrd, fitz, rapidocr_onnxruntime" >nul 2>nul
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto failed
)
echo Client: http://127.0.0.1:8000
echo Bank: http://127.0.0.1:8000/bank
".venv\Scripts\python.exe" product.py
goto end
:failed
echo Setup failed. See the error above.
pause
exit /b 1
:end
endlocal
