@echo off
rem EmploymentMaxxing launcher for Windows: double-click this file.
rem It runs start.ps1 next to it, which checks for uv and then starts the app in your browser.
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" %*
set "EXITCODE=%ERRORLEVEL%"
if not "%EXITCODE%"=="0" (
  echo.
  echo EmploymentMaxxing stopped. Read the message above, then press any key to close this window.
  pause >nul
)
exit /b %EXITCODE%
