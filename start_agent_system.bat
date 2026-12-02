@echo off
chcp 65001 >nul

setlocal
cd /d "%~dp0"
set "PYTHONPATH="
if not defined BACKEND_PYTHON set "BACKEND_PYTHON=%~dp0.venv-backend\Scripts\python.exe"
if not exist "%BACKEND_PYTHON%" set "BACKEND_PYTHON=C:\Program Files\Python39\python.exe"
if not exist "%BACKEND_PYTHON%" (
    echo Python 3.9 not found. Nothing started.
    pause
    exit /b 1
)
"%BACKEND_PYTHON%" "%~dp0scripts\start_local_system.py" %*
set "RESULT=%ERRORLEVEL%"
if not defined AGENT_LAUNCHER_NO_PAUSE pause
exit /b %RESULT%
