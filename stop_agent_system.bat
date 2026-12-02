@echo off
call "%~dp0start_agent_system.bat" --stop %*
exit /b %ERRORLEVEL%
