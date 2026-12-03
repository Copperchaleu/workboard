@echo off
setlocal DisableDelayedExpansion
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-windows.ps1" %*
set "WORKBOARD_EXIT=%errorlevel%"
if not "%WORKBOARD_EXIT%"=="0" pause
exit /b %WORKBOARD_EXIT%
