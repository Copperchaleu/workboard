@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  python start.py %*
) else (
  py -3 start.py %*
)
set "WORKBOARD_EXIT=%errorlevel%"
if not "%WORKBOARD_EXIT%"=="0" pause
exit /b %WORKBOARD_EXIT%
