@echo off
set "PY=C:\projection_venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Python venv not found: %PY%
  echo Run setup_windows.cmd first ^(double click it^).
  pause
  exit /b 1
)
pushd "%~dp0"
"%PY%" launcher.py play_video %1 %2 %3 %4 %5 %6 %7 %8 %9
set "RC=%ERRORLEVEL%"
popd
echo.
echo exit code: %RC%
echo The log file path is printed above on the line starting with "log:".
pause
exit /b %RC%
