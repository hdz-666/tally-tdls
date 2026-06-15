@echo off
echo ============================================
echo  Tally to Supabase Sync Agent
echo ============================================
echo.
echo Starting sync agent on http://localhost:5000
echo.
echo Health check: http://localhost:5000/health
echo Force full sync: POST http://localhost:5000/sync/full
echo.
echo Press Ctrl+C to stop.
echo.
cd /d "%~dp0"
python main.py
pause
