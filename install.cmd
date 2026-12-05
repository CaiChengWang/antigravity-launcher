@echo off
setlocal
cd /d "%~dp0"
where py.exe >nul 2>nul
if errorlevel 1 goto python
py -3 windows\install.py %*
goto finish
:python
where python.exe >nul 2>nul
if errorlevel 1 goto missing
python windows\install.py %*
goto finish
:missing
echo Install Python 3.9+ with Tcl/Tk from https://www.python.org/downloads/windows/
exit /b 1
:finish
if errorlevel 1 exit /b 1
exit /b 0
