@echo off
setlocal
pushd "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Python virtual environment not found at ".venv\Scripts\python.exe".
    echo Create it first with: python -m venv .venv ^&^& .venv\Scripts\pip install -r requirements.txt
    popd
    exit /b 1
)

if not exist "backend\app\main.py" (
    echo [ERROR] Backend entrypoint "backend\app\main.py" not found.
    popd
    exit /b 1
)

if /I "%~1"=="--check" (
    ".venv\Scripts\python.exe" -m uvicorn --version
    set "EXIT_CODE=%ERRORLEVEL%"
    popd
    exit /b %EXIT_CODE%
)

set "PYTHONUNBUFFERED=1"
echo Starting HunarLink AI Voice Backend on http://127.0.0.1:8000 ...
".venv\Scripts\python.exe" -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --reload %*
set "EXIT_CODE=%ERRORLEVEL%"

popd
exit /b %EXIT_CODE%
