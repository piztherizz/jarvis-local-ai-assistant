@echo off
rem Copyright (c) 2026 piztherizz. All rights reserved. The file LICENSE says what is allowed.
rem Installs what JARVIS needs. Run it once on a new computer, before start_jarvis.bat.
setlocal
cd /d "%~dp0"
title JARVIS set-up
if not exist "jarvis\setup.py" (
    echo Please unpack the complete ZIP file first, and start setup.bat in the unpacked folder.
    goto problem
)

echo J.A.R.V.I.S set-up
echo.
echo This downloads about 60 MB of Python packages and speech recognition into this folder,
echo and the AI model of about 2 GB into Ollama. Close this window to cancel.
echo.
pause
echo.

rem Find a 64-bit Python 3.11 with Tkinter.
set "PYTHON="
call :try "%~dp0.venv\Scripts\python.exe"
call :try "%USERPROFILE%\miniconda3\envs\jarvis\python.exe"
call :try "%USERPROFILE%\anaconda3\envs\jarvis\python.exe"
call :try "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
call :try "%ProgramFiles%\Python311\python.exe"
for /f "delims=" %%P in ('py.exe -3.11 -c "import sys; print(sys.executable)" 2^>nul') do call :try "%%P"
for /f "delims=" %%P in ('where.exe python.exe 2^>nul') do call :try "%%P"
if not defined PYTHON (
    echo Python 3.11 was not found. Its official installer opens in your browser now.
    echo Install it, and then start setup.bat again.
    start "" "https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe"
    goto problem
)

"%PYTHON%" -m jarvis.setup
if errorlevel 1 goto problem
echo.
choice /c YN /m "Start JARVIS now"
if errorlevel 2 exit /b 0
call "%~dp0start_jarvis.bat"
exit /b 0

rem Remember this Python if none was found yet and it is the right version.
:try
if defined PYTHON exit /b 0
if not exist "%~1" exit /b 0
"%~1" -c "import sys, tkinter, venv; sys.exit(sys.version_info[:2] != (3, 11) or sys.maxsize < 2**32)" >nul 2>&1
if not errorlevel 1 set "PYTHON=%~1"
exit /b 0

:problem
echo.
pause
exit /b 1
