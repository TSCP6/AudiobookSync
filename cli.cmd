@echo off
setlocal
set "backend=cpu"
findstr /x "gpu" "%~dp0.local\backend.txt" >nul 2>nul && set "backend=gpu"
if not exist "%~dp0.local\%backend%\Scripts\python.exe" (
    echo Please run install.cmd first.
    exit /b 1
)
"%~dp0.local\%backend%\Scripts\python.exe" -B -E -s -X utf8 -u "%~dp0app\make.py" %*
