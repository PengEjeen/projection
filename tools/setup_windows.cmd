@echo off
echo WARNING: this script creates C:\projection_venv and installs packages into it.
echo It also installs yt-dlp on this PC with winget (package yt-dlp.yt-dlp), which changes your PATH
echo and may install packages it depends on, such as FFmpeg and Deno. It deletes nothing.
echo Close this window now to cancel.
pause
set "VENV=C:\projection_venv"
if not exist "%VENV%\Scripts\python.exe" (
  echo Creating venv with:
  py -3 -c "import sys; print(sys.executable, sys.version)"
  py -3 -m venv "%VENV%"
  if errorlevel 1 (
    echo Could not create the venv. Is Python 3 from python.org installed ^(with tcl/tk^)?
    pause
    exit /b 1
  )
) else (
  echo venv already exists: %VENV%
)
"%VENV%\Scripts\python.exe" -m pip install glfw moderngl numpy opencv-python scipy
if errorlevel 1 (
  echo pip install FAILED
  pause
  exit /b 1
)
"%VENV%\Scripts\python.exe" -m pip install "windows-capture>=2.0.1,<3"
if errorlevel 1 echo WARNING: windows-capture was not installed. Window capture is unavailable; everything else works.
"%VENV%\Scripts\python.exe" -c "import sys,glfw,moderngl,numpy,cv2,scipy,tkinter; print(sys.version); print('glfw',glfw.__version__,'moderngl',moderngl.__version__,'numpy',numpy.__version__,'cv2',cv2.__version__,'scipy',scipy.__version__,'tk',tkinter.TkVersion)"
if errorlevel 1 (
  echo Import check FAILED. Python from python.org with tcl/tk is needed ^(tkinter^).
  pause
  exit /b 1
)
set "HAVE_YTDLP="
where yt-dlp.exe >nul 2>&1 && set "HAVE_YTDLP=1"
if exist "%LOCALAPPDATA%\Microsoft\WinGet\Links\yt-dlp.exe" set "HAVE_YTDLP=1"
if exist "%ProgramFiles%\WinGet\Links\yt-dlp.exe" set "HAVE_YTDLP=1"
if exist "%ProgramW6432%\WinGet\Links\yt-dlp.exe" set "HAVE_YTDLP=1"
if defined HAVE_YTDLP (
  echo yt-dlp is already installed.
) else (
  winget install --exact --id yt-dlp.yt-dlp || echo WARNING: yt-dlp was not installed. Video links are unavailable; everything else works.
)
echo.
echo Done. Next: double click diagnose.cmd, then run_grid_map.cmd
pause
exit /b 0
