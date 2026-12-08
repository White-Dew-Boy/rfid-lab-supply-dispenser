@echo off
setlocal

set "gui_python=%~dp0.venv\Scripts\python.exe"
set "gui_python_args="
if exist "%gui_python%" (
    "%gui_python%" -c "import tkinter" >nul 2>&1
    if not errorlevel 1 goto launch
)

set "gui_python=py"
set "gui_python_args=-3"
py -3 -c "import tkinter" >nul 2>&1
if not errorlevel 1 goto launch

set "gui_python=python"
set "gui_python_args="
python -c "import tkinter" >nul 2>&1
if not errorlevel 1 goto launch

echo Python 3 with Tkinter is required to start the RFID simulator.
pause
exit /b 1

:launch
"%gui_python%" %gui_python_args% -c "import subprocess, sys; subprocess.Popen([sys.executable] + sys.argv[1:], creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)" "%~dp0code\simulator" --gui %*
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
