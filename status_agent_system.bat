@echo off
call "%~dp0start_agent_system.bat" --status %*
exit /b %ERRORLEVEL%
