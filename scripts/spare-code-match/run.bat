@echo off
chcp 65001 >nul
set PYTHONUTF8=1
pushd "%~dp0"
set PY=python
where py >nul 2>nul && set PY=py -3
%PY% -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul
if errorlevel 1 (
  echo Python 3.10+ not found. Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  goto end
)
%PY% -c "import openpyxl" >nul 2>nul
if errorlevel 1 (
  echo Installing openpyxl ...
  %PY% -m pip install --user openpyxl
)
%PY% match.py %*
:end
echo.
pause
popd
