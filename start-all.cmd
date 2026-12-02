@echo off
setlocal
set "ROOT_DIR=%~dp0"

if /I "%~1"=="--check" (
    call "%ROOT_DIR%start-backend.cmd" --check || exit /b 1
    call "%ROOT_DIR%start-frontend.cmd" --check || exit /b 1
    echo Starter scripts check OK.
    exit /b 0
)

echo Launching HunarLink Voice Assistant ^(Backend :8000 + Frontend :5173^)...
start "HunarLink Backend (8000)" cmd /k call "%ROOT_DIR%start-backend.cmd"
start "HunarLink Frontend (5173)" cmd /k call "%ROOT_DIR%start-frontend.cmd"
