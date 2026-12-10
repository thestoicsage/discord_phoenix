@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "SCRIPT=%~dp0phoenix_runtime.pyw"
if not exist "%SCRIPT%" (
    echo [ERROR] phoenix_runtime.pyw is missing next to this file.
    pause
    exit /b 1
)

rem 1) Prefer the Python launcher. Verify 64-bit Python 3.10+ first.
where pyw.exe >nul 2>nul
if not errorlevel 1 (
    py -3-64 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) and sys.maxsize > 2**32 else 1)" >nul 2>nul
    if not errorlevel 1 (
        start "" pyw.exe -3-64 "%SCRIPT%"
        exit /b 0
    )
)

rem 2) Use python.exe from PATH, then its sibling pythonw.exe.
for /f "delims=" %%P in ('where python.exe 2^>nul') do (
    if exist "%%~dpPpythonw.exe" (
        "%%~fP" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) and sys.maxsize > 2**32 else 1)" >nul 2>nul
        if not errorlevel 1 (
            start "" "%%~dpPpythonw.exe" "%SCRIPT%"
            exit /b 0
        )
    )
)

rem 3) Last resort: pythonw.exe already on PATH.
where pythonw.exe >nul 2>nul
if not errorlevel 1 (
    start "" pythonw.exe "%SCRIPT%"
    exit /b 0
)

echo.
echo [ERROR] 64-bit Python 3.10 or newer was not found.
echo.
echo Install it from:
echo   https://www.python.org/downloads/windows/
echo During setup, select "Add python.exe to PATH".
echo.
pause
exit /b 1
