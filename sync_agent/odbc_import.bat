@echo off
echo ============================================
echo  Tally ODBC Historical Bulk Import
echo ============================================
echo.
echo This does a one-time full import of all historical data via ODBC.
echo Use this BEFORE starting the regular sync agent (main.py).
echo.
echo Prerequisites:
echo  - Tally is open with the correct company loaded
echo  - ODBC server enabled in Tally (Gateway > F12 > Connectivity)
echo  - Tally ODBC 32-bit driver installed
echo.
pause
cd /d "%~dp0"
python odbc_import.py
echo.
echo Done. Check odbc_import.log for details.
pause
