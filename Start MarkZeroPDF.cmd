@echo off
rem Starts MarkZeroPDF and opens it in the browser. Safe to double-click again: a running copy is reused.
setlocal EnableExtensions
title MarkZeroPDF
cd /d "%~dp0"

rem Inside the installed Windows app this file is kept only so that the app can hand out a complete copy of the
rem program. The app carries its own Python and keeps its records elsewhere, so there the app itself is started.
if exist "..\MarkZeroPDF.exe" if exist "..\runtime\pythonw.exe" (
  start "" "..\MarkZeroPDF.exe"
  exit /b 0
)

rem Find a real Python. Windows ships a "python" placeholder that only opens the Store, so each candidate is run.
set "PY="
call :try python
if not defined PY call :try py -3
if not defined PY (
  echo.
  echo MarkZeroPDF needs Python 3.10 or newer, and it was not found on this computer.
  echo.
  echo   1. Install Python from https://www.python.org/downloads/
  echo      On the first installer screen, tick "Add python.exe to PATH".
  echo   2. Double-click "Start MarkZeroPDF" again.
  echo.
  pause
  exit /b 1
)

rem Exit code 3 means only the add-on packages are missing. Anything else is explained by the check itself.
%PY% -B qc.py check
if errorlevel 4 goto failed
if errorlevel 3 goto install
if errorlevel 1 goto failed
goto run

:install
echo.
echo These are downloaded from the Python Package Index. This is needed once per computer.
echo.
choice /c YN /m "Install them now"
if errorlevel 2 exit /b 1
%PY% -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
  echo.
  echo The packages could not be installed. Check the internet connection and try again.
  echo If your office blocks downloads, ask IT to run:  python -m pip install -r requirements.txt
  echo.
  pause
  exit /b 1
)
%PY% -B qc.py check
if errorlevel 1 goto failed

:run
rem Exit code 75 means MarkZeroPDF updated itself (Workspace, Updates): the new version is started right away.
set "MARKZERO_RESTART_EXIT=75"
set "OPEN=--open"
if /i "%~1"=="restarted" set "OPEN="
%PY% -B qc.py serve %OPEN%
:served
if errorlevel 75 goto updated
if errorlevel 1 goto failed
exit /b 0

:updated
rem A newer copy of this script waits beside it when the update changed it. Windows reads a script while it runs, so
rem the whole block below is read before the new script takes this one's place and starts in a new window.
if exist "Start MarkZeroPDF.cmd.next" (
  move /y "Start MarkZeroPDF.cmd.next" "Start MarkZeroPDF.cmd" >nul
  start "MarkZeroPDF" cmd /c call "%~f0" restarted
  exit
)
echo.
echo MarkZeroPDF was updated. Starting the new version...
%PY% -B qc.py check
if errorlevel 4 goto failed
if errorlevel 3 goto install
if errorlevel 1 goto failed
%PY% -B qc.py serve
goto served

:failed
echo.
pause
exit /b 1

:try
%* -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=%*"
exit /b 0
