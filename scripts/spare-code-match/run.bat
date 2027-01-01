@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
set PY=python
where py >nul 2>nul && set PY=py -3
%PY% -c "import openpyxl" 2>nul || %PY% -m pip install --user openpyxl
%PY% match.py %*
echo.
pause
