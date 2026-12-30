@echo off
rem Double-click me. Installs or upgrades Key Box. Your keys are never touched.
if not exist "%~dp0install.ps1" (
  echo STOPPED: this was started from inside the zip.
  echo Next: right-click the zip, choose Extract All, open the extracted keybox folder, and double-click install.cmd there.
  pause
  exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
echo.
pause
