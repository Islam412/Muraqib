@echo off
setlocal
cd /d "%~dp0"

set "PY_CMD="
where py >nul 2>nul
if %errorlevel%==0 set "PY_CMD=py -3"

if not defined PY_CMD (
  where python >nul 2>nul
  if %errorlevel%==0 set "PY_CMD=python"
)

if not defined PY_CMD (
  where python3 >nul 2>nul
  if %errorlevel%==0 set "PY_CMD=python3"
)

if not defined PY_CMD (
  echo Python 3.10+ is required but was not found. Please install Python and retry.
  echo https://www.python.org/downloads/
  pause
  exit /b 1
)

%PY_CMD% run.py
set "EXIT_CODE=%errorlevel%"
if not "%EXIT_CODE%"=="0" (
  echo.
  echo Muraqib exited with error code %EXIT_CODE%.
)
pause
endlocal
