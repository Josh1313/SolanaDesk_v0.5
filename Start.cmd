@echo off
setlocal
cd /d "%~dp0"
title Solana Autonomous Desk - PAPER ONLY
if not defined LOCALAPPDATA goto failed
set "WALLET_ROOT=%LOCALAPPDATA%\SolanaAutonomousDesk\wallets"
if exist ".venv\Scripts\python.exe" goto verify
where py >nul 2>nul
if errorlevel 1 goto pythonFallback
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)" >nul 2>nul
if errorlevel 1 goto pythonFallback
py -3 -m venv .venv || goto failed
goto verify
:pythonFallback
where python >nul 2>nul
if errorlevel 1 goto noPython
python -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)" >nul 2>nul
if errorlevel 1 goto noPython
python -m venv .venv || goto failed
:verify
.venv\Scripts\python.exe -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)" || goto noPython
.venv\Scripts\python.exe -c "from zoneinfo import ZoneInfo; ZoneInfo('Europe/Madrid')" >nul 2>nul
if not errorlevel 1 goto run
echo Installing required local Python package...
.venv\Scripts\python.exe -m pip install -r requirements.txt || goto failed
:run
if /I "%~1"=="parallel" goto parallel
echo Starting the paper-only desk. Keep this window open while monitoring.
echo Wallet history: "%WALLET_ROOT%"
.venv\Scripts\python.exe -m desk.app --root "%WALLET_ROOT%" || goto failed
exit /b 0
:parallel
echo Comparing three paper portfolios with public market data. Keep this window open.
echo Results: "%LOCALAPPDATA%\SolanaAutonomousDesk\parallel\latest.json"
.venv\Scripts\python.exe -m desk.parallel --root "%LOCALAPPDATA%\SolanaAutonomousDesk\parallel" --cycles 0
if errorlevel 1 pause
exit /b
:noPython
echo Python 3.11 or newer is required. Install it from https://www.python.org/downloads/windows/ and reopen Start.cmd.
echo If the existing .venv is obsolete, rename only .venv and retry. Never remove your data folder.
pause
exit /b 1
:failed
echo Application stopped. Check the message above. Your wallet history remains in "%WALLET_ROOT%".
pause
exit /b 1
