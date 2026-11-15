@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "CORE_PYTHON=%~dp0.uv-python\cpython-3.11.15-windows-x86_64-none\python.exe"
set "PYTHONPATH=%USERPROFILE%\Downloads\setup_scripts_windows\setup_scripts_windows\agent-studio\backend\.venv\Lib\site-packages"
set "PYTHONIOENCODING=utf-8"
set "MODEL_PROVIDER=OpenAI"
set "MODEL_NAME=qwen-plus"
set "API_BASE=https://dashscope.aliyuncs.com/compatible-mode/v1"
if not exist "%CORE_PYTHON%" (
    echo Core Python not found. No API requests made.
    pause
    exit /b 1
)
echo Six demo cases: real Qwen decisions with simulated tool results.
echo No papers or business database are read. API usage is billable.
echo Key input is hidden and not saved. Ctrl+C cancels.
"%CORE_PYTHON%" backend\scripts\evaluate_agent_semantics.py --demo --quiet --prompt-key --output backend\temp\agent_demo_real_latest.json
set "RESULT=%ERRORLEVEL%"
echo.
echo Exit code: %RESULT% ^(0 passed, 1 case failures, 2 missing key/account blocked^).
echo If a run completed, report: backend\temp\agent_demo_real_latest.json
pause
exit /b %RESULT%
