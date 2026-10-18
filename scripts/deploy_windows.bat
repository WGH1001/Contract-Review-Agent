@echo off
REM ============================================================================
REM Contract-Review-Agent V2.0 - Windows One-Click Deployment Script
REM Pure ASCII script to avoid Windows CMD codepage encoding issues.
REM Usage: scripts\deploy_windows.bat [--check-only]
REM ============================================================================

setlocal EnableDelayedExpansion

REM Navigate to project root directory (parent of scripts\)
cd /d "%~dp0.."
set "PROJECT_ROOT=%CD%"
echo [INFO] Project root: %PROJECT_ROOT%

REM 1. Check Python availability
where python >nul 2>nul
if %ERRORLEVEL% neq 0 (
    echo [ERROR] Python is not found in PATH. Please install Python 3.12+.
    exit /b 1
)

REM 2. Ensure virtual environment (.venv) exists
if not exist ".venv\Scripts\python.exe" (
    echo [STEP 1/4] Creating Python virtual environment in .venv ...
    python -m venv .venv
    if !ERRORLEVEL! neq 0 (
        echo [ERROR] Failed to create virtual environment.
        exit /b 1
    )
) else (
    echo [STEP 1/4] Virtual environment .venv already exists.
)

REM 3. Install / update Python dependencies
echo [STEP 2/4] Installing Python dependencies from requirements.txt ...
".venv\Scripts\pip.exe" install -r requirements.txt
if %ERRORLEVEL% neq 0 (
    echo [ERROR] pip install failed. Please check your network or requirements.txt.
    exit /b 1
)

REM 4. Check frontend build artifacts (frontend\dist\index.html)
if not exist "frontend\dist\index.html" (
    echo [STEP 3/4] frontend\dist\index.html not found. Checking Node.js ...
    where npm >nul 2>nul
    if !ERRORLEVEL! equ 0 (
        echo [INFO] Node.js detected. Building Vue3 frontend bundle ...
        pushd frontend
        call npm install
        if !ERRORLEVEL! neq 0 (
            popd
            echo [ERROR] npm install failed in frontend directory.
            exit /b 1
        )
        call npm run build
        if !ERRORLEVEL! neq 0 (
            popd
            echo [ERROR] npm run build failed in frontend directory.
            exit /b 1
        )
        popd
        echo [INFO] Frontend production bundle built successfully.
    ) else (
        echo [WARN] Node.js / npm not found. Starting in backend-only API mode.
    )
) else (
    echo [STEP 3/4] Frontend bundle frontend\dist\index.html is ready.
)

REM Support --check-only flag for non-blocking syntax/branch verification
if /i "%~1"=="--check-only" (
    echo [OK] Pre-flight deployment checks completed (--check-only mode).
    exit /b 0
)

REM 5. Launch FastAPI single-port full-stack server via Uvicorn
echo ============================================================================
echo [STEP 4/4] Starting Contract-Review-Agent V2.0 Server ...
echo [URL]      Web UI and API: http://127.0.0.1:8000
echo [URL]      OpenAPI Docs  : http://127.0.0.1:8000/docs
echo [ACCOUNTS] specialist / 123456  OR  admin / admin123
echo ============================================================================
".venv\Scripts\python.exe" -m uvicorn backend.main:app --host 0.0.0.0 --port 8000

endlocal