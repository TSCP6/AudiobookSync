@echo off
setlocal
cd /d "%~dp0"
if not exist ".local\backend.txt" (
    call install.cmd
    if errorlevel 1 exit /b 1
)
set "backend=cpu"
findstr /x "gpu" ".local\backend.txt" >nul && set "backend=gpu"
if not exist ".local\%backend%\Scripts\pythonw.exe" (
    echo Please run install.cmd to repair this installation.
    pause
    exit /b 1
)
start "" ".local\%backend%\Scripts\pythonw.exe" -B -E -s -X utf8 "app\gui.py"
