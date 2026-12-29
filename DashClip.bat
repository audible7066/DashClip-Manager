@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "CHECK=import sys; sys.exit(sys.version_info < (3, 9))"

where pyw >nul 2>nul
if errorlevel 1 goto try_python
py -3 -c "%CHECK%" >nul 2>nul
if errorlevel 1 goto try_python
start "" pyw -3 -m dashclip %*
exit /b 0

:try_python
where pythonw >nul 2>nul
if errorlevel 1 goto try_uv
python -c "%CHECK%" >nul 2>nul
if errorlevel 1 goto try_uv
start "" pythonw -m dashclip %*
exit /b 0

:try_uv
set "UV=uv"
where uv >nul 2>nul
if errorlevel 1 set "UV=%USERPROFILE%\.local\bin\uv.exe"
if not "%UV%"=="uv" if not exist "%UV%" goto no_python
"%UV%" run --no-project --python 3.13 python -m dashclip %*
if errorlevel 1 pause
exit /b 0

:no_python
echo.
echo  Python 3.9 or later is missing. Install it with:
echo.
echo      winget install Python.Python.3.13
echo.
echo  and then start this file again.
echo.
pause
exit /b 1
