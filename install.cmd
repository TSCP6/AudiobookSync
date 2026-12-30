@echo off
setlocal
pushd "%~dp0"
py -3.13 -V >nul 2>nul
if errorlevel 1 (
    python -X utf8 install.py %*
) else (
    py -3.13 -X utf8 install.py %*
)
set "rc=%errorlevel%"
if not "%rc%"=="0" echo Setup failed. Check Python 3.13 x64 and your network.
popd
if "%~1"=="" pause
exit /b %rc%

