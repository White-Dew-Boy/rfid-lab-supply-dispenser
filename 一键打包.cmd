@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
set "PY=release\.venv\Scripts\python.exe"
set "WORK=release\.build"
set "PYTHONUTF8=1"
set "PYTHONPATH="
set "PYTHONHOME="
set "RC=1"

echo [1/5] Checking Python and build tools
if not exist "code\host\start.py" goto failed
if not exist "code\simulator\__main__.py" goto failed
if exist "%PY%" goto deps
set "BOOT=py -3"
py -3 -c "import tkinter,venv" >nul 2>&1
if errorlevel 1 set "BOOT=python"
%BOOT% -c "import tkinter,venv,sys; assert sys.version_info >= (3,10) and sys.maxsize > 2**32" >nul 2>&1
if errorlevel 1 goto needpython
%BOOT% -m venv release\.venv || goto failed

:deps
"%PY%" -c "import tkinter,sys; assert sys.version_info >= (3,10) and sys.maxsize > 2**32" || goto needpython
"%PY%" -m pip install --disable-pip-version-check "pyinstaller==6.22.3" "pyserial==3.5" || goto failed
if not exist "%WORK%" mkdir "%WORK%"
for /f %%T in ('release\.venv\Scripts\python.exe -c "import time; print(time.strftime('%%Y%%m%%d-%%H%%M%%S'))"') do set "STAMP=%%T"
if not defined STAMP goto failed
set "OUT=release\RFID-Windows-x64-%STAMP%"
if exist "%OUT%.zip" goto failed
mkdir "%OUT%" || goto failed
set "OPTS=--noconfirm --onefile --noupx --log-level WARN --paths code --workpath %WORK% --specpath %WORK% --distpath %OUT%"

echo [2/5] Building RFID Host
"%PY%" -m PyInstaller %OPTS% --paths code\host --hide-console hide-early --name RFID-Host code\host\start.py || goto failed

echo [3/5] Building RFID Simulator
> "%WORK%\sim_gui.py" echo import sys
>>"%WORK%\sim_gui.py" echo from simulator.__main__ import main
>>"%WORK%\sim_gui.py" echo if len(sys.argv) == 1: sys.argv.append('--gui')
>>"%WORK%\sim_gui.py" echo sys.exit(main())
"%PY%" -m PyInstaller %OPTS% --hide-console hide-early --name RFID-Simulator "%WORK%\sim_gui.py" || goto failed

echo [4/5] Preparing configuration and admin setup
if not exist "code\host\config.ini" goto admin
copy /y "code\host\config.ini" "%OUT%\config.ini" >nul || goto failed
:admin
> "%OUT%\admin-init.cmd" echo @echo off
>>"%OUT%\admin-init.cmd" echo "%%~dp0RFID-Host.exe" admin-init --user admin
>>"%OUT%\admin-init.cmd" echo pause
"%PY%" -c "import pathlib,sys; p=pathlib.Path(sys.argv[1]); (p/'admin-init.cmd').rename(p/'\u521d\u59cb\u5316\u7ba1\u7406\u5458.cmd')" "%OUT%" || goto failed

echo [5/5] Checking executables and creating ZIP
"%OUT%\RFID-Host.exe" --help >nul || goto failed
"%OUT%\RFID-Simulator.exe" --help >nul || goto failed
"%PY%" -c "import shutil,sys,zipfile; p=sys.argv[1]; z=shutil.make_archive(p,'zip',p); assert zipfile.ZipFile(z).testzip() is None" "%OUT%" || goto failed
echo Build complete: %OUT%.zip
set "RC=0"
goto finish

:needpython
echo Please install 64-bit Python 3.10 or newer with Tcl/Tk and pip.
:failed
echo Build failed. Check the error above. The first installation requires internet access.
:finish
popd
if /i not "%~1"=="--no-pause" pause
exit /b %RC%
