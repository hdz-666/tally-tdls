@echo off
echo ============================================
echo  Tally to Supabase Sync Agent - Setup
echo ============================================
echo.

:: Check Python
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found in PATH.
    echo Please install Python 3.10+ from https://python.org
    echo Make sure to check "Add Python to PATH" during installation.
    pause
    exit /b 1
)

echo [OK] Python found:
python --version
echo.

:: Upgrade pip
echo Upgrading pip...
python -m pip install --upgrade pip --quiet

:: Install dependencies
echo Installing dependencies...
python -m pip install -r requirements.txt

if errorlevel 1 (
    echo.
    echo [ERROR] Failed to install dependencies.
    echo Try running this script as Administrator.
    pause
    exit /b 1
)

echo.
echo ============================================
echo  Setup complete!
echo ============================================
echo.
echo NEXT STEPS:
echo.
echo 1. Edit config.json and fill in your Supabase URL and service_role_key.
echo.
echo 2. Run schema.sql in your Supabase SQL Editor
echo    (Dashboard > SQL Editor > New Query > paste schema.sql contents).
echo.
echo 3. Load TallySupabaseSync.tdl in Tally Prime:
echo    Gateway of Tally > F12 > Product ^& Features > TDL Configuration
echo    Add the full path to TallySupabaseSync.tdl and press Enter.
echo.
echo 4. Run start.bat to start the sync agent.
echo.
pause
