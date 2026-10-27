@echo off
set PY=%~dp0..\.venv\Scripts\python.exe
if not exist "%PY%" (
  echo Missing venv Python: %PY%
  exit /b 1
)
"%PY%" %*
