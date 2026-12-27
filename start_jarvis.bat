@echo off
rem Copyright (c) 2026 piztherizz. All rights reserved. The file LICENSE says what is allowed.
rem Starts everything JARVIS needs: the local AI (Ollama), then JARVIS itself.
rem All paths are relative or found automatically, so the folder can be moved.
setlocal
cd /d "%~dp0"

rem 1. Find Python: the one made by setup.bat, the "jarvis" Conda environment, or another.
set "PYTHON=python.exe"
for %%F in (miniconda3 anaconda3) do (
    if exist "%USERPROFILE%\%%F\envs\jarvis\python.exe" set "PYTHON=%USERPROFILE%\%%F\envs\jarvis\python.exe"
)
if exist "%~dp0.venv\Scripts\python.exe" set "PYTHON=%~dp0.venv\Scripts\python.exe"
"%PYTHON%" -c "import sys, requests, tkinter; sys.exit(sys.version_info[:2] != (3, 11))" >nul 2>&1
if errorlevel 1 (
    echo JARVIS is not installed completely. Please start setup.bat first.
    goto problem
)

rem 2. Start Ollama, unless it is already running.
call :check_ollama
if not errorlevel 1 goto start_jarvis
set "OLLAMA=ollama.exe"
if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" set "OLLAMA=%LOCALAPPDATA%\Programs\Ollama\ollama.exe"
where "%OLLAMA%" >nul 2>&1
if errorlevel 1 if not exist "%OLLAMA%" (
    echo Ollama was not found. JARVIS will start, but without AI replies.
    goto start_jarvis
)
echo Starting the local AI...
start "Ollama for JARVIS" /min "%OLLAMA%" serve
for /l %%N in (1,1,20) do (
    call :check_ollama
    if not errorlevel 1 goto start_jarvis
    ping -n 2 127.0.0.1 >nul
)
echo Ollama did not answer in time. JARVIS will start anyway.

rem 3. Start JARVIS without keeping this terminal busy.
:start_jarvis
echo Starting JARVIS...
start "" "%PYTHON:python.exe=pythonw.exe%" "%~dp0main.py"
exit /b 0

:check_ollama
curl.exe --silent --noproxy "*" --max-time 2 --output nul http://127.0.0.1:11434/api/version
exit /b %errorlevel%

:problem
pause
exit /b 1
