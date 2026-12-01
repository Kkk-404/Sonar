@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>&1
if not errorlevel 1 (
  py -3 launch.py
) else (
  where python >nul 2>&1
  if errorlevel 1 (
    echo Python 3 is required. Install Python, then double-click start.bat again.
    pause
    exit /b 1
  )
  python launch.py
)
if errorlevel 1 pause
