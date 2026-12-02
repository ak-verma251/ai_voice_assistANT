@echo off
setlocal
pushd "%~dp0frontend"

if not exist "package.json" (
    echo [ERROR] Frontend manifest "frontend\package.json" not found.
    popd
    exit /b 1
)

where npm >nul 2>nul
if errorlevel 1 (
    echo [ERROR] npm is not available on PATH. Install Node.js LTS first.
    popd
    exit /b 1
)

if not exist "node_modules" (
    echo Installing frontend dependencies...
    call npm install
    if errorlevel 1 (
        popd
        exit /b 1
    )
)

if /I "%~1"=="--check" (
    call npm --version
    set "EXIT_CODE=%ERRORLEVEL%"
    popd
    exit /b %EXIT_CODE%
)

echo Starting HunarLink AI Voice Frontend on http://localhost:5173 ...
call npm run dev %*
set "EXIT_CODE=%ERRORLEVEL%"

popd
exit /b %EXIT_CODE%
