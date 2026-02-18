@echo off
setlocal
cd /d "%~dp0"

echo [1/5] Checking Python...
set "PYTHON=python"
%PYTHON% --version >nul 2>&1 || set "PYTHON=py -3"
%PYTHON% --version >nul 2>&1 || (
  echo Python 3 was not found.
  echo Install Python 3.10+ and run this script again.
  pause
  exit /b 1
)

echo [2/5] Upgrading pip...
%PYTHON% -m pip install --upgrade pip
if errorlevel 1 (
  echo Failed to upgrade pip.
  pause
  exit /b 1
)

echo [3/5] Installing optional anti-AFK dependency (vgamepad)...
%PYTHON% -m pip install vgamepad
if errorlevel 1 (
  echo vgamepad install failed. The tracker still works without it,
  echo but ViGEmBus anti-AFK mode may be limited.
)

echo [4/5] Applying Roblox FastFlags...
%PYTHON% main.py --setup-fastflags

echo [5/5] Setup complete.
echo If you want full controller anti-AFK support, install ViGEmBus:
echo https://github.com/nefarius/ViGEmBus/releases

echo.
set /p RUN_TRACKER=Launch Sol's RNG Tracker now? (Y/N): 
if /i "%RUN_TRACKER%"=="Y" (
  %PYTHON% main.py
)

pause
exit /b 0
