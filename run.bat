@echo off
setlocal
set "PYTHONDONTWRITEBYTECODE=1"
chcp 65001 >nul
set "ROOT=%~dp0"
set "PYTHON_EXE="
if exist "%ROOT%.venv\Scripts\python.exe" set "PYTHON_EXE=%ROOT%.venv\Scripts\python.exe"
if not defined PYTHON_EXE for /f "delims=" %%P in ('uv --offline --no-cache python find --no-project ">=3.10" 2^>nul') do set "PYTHON_EXE=%%P"
if defined PYTHON_EXE goto found
for /f "delims=" %%P in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do set "PYTHON_EXE=%%P"
if not defined PYTHON_EXE set "PYTHON_EXE=python"
:found
"%PYTHON_EXE%" -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>nul
if errorlevel 1 (
    echo Python 3.10+ is required. Install Python and enable the PATH option.
    if "%~1"=="" pause
    exit /b 1
)
if "%~1"=="--offline" goto cli
if "%~1"=="--online" goto cli
if not "%~1"=="" (
    echo Usage: run.bat [--offline or --online]
    exit /b 2
)
"%PYTHON_EXE%" -X utf8 "%ROOT%evaluate.py" --menu
set "RC=%errorlevel%"
pause
exit /b %RC%
:cli
"%PYTHON_EXE%" -X utf8 "%ROOT%evaluate.py" %*
exit /b %errorlevel%
