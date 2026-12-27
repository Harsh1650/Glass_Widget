@echo off
setlocal
title Glass Widget
cd /d "%~dp0"
if not exist install.py (
  echo.
  echo   Please unzip the whole download first, then run install.bat from there.
  echo.
  pause
  exit /b 1
)
set "PY="
for %%p in ("py -3" "python" "python3") do if not defined PY (
  %%~p -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 9) and sys.maxsize > 2**32 else 1)" >nul 2>nul && set "PY=%%~p"
)
if not defined PY (
  echo.
  echo   The widgets need the 64-bit version of Python 3.9 or newer. It is free:
  echo   https://www.python.org/downloads/
  echo.
  echo   Install it, then run this again.
  echo.
  pause
  exit /b 1
)
%PY% install.py %*
echo.
if not defined GLASS_NO_PAUSE pause
