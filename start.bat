@echo off
setlocal EnableExtensions
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Creating virtual environment...
  py -3 -m venv .venv
  if errorlevel 1 (
    echo Python 3.12+ is required.
    pause
    exit /b 1
  )
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo Failed to install dependencies.
    pause
    exit /b 1
  )
)

if not exist ".env" copy /Y ".env.example" ".env" >nul

set "PYTHONPATH=%~dp0backend;%~dp0"
set "URL=http://127.0.0.1:8000"

powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 1 '%URL%/healthz'; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }" >nul 2>&1
if %errorlevel%==0 (
  start "" "%URL%"
  exit /b 0
)

echo Starting PFC Arsenal Dzerzhinsk RPE...
start "PFC Arsenal Dzerzhinsk" cmd /k "cd /d ""%~dp0"" && set PYTHONPATH=%~dp0backend;%~dp0 && "".venv\Scripts\python.exe"" backend\run.py"

powershell -NoProfile -Command "$u='%URL%/healthz'; for ($i=0; $i -lt 40; $i++) { try { $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 1 $u; if ($r.StatusCode -eq 200) { exit 0 } } catch {} Start-Sleep -Milliseconds 250 }; exit 1"
if errorlevel 1 (
  echo Server did not respond at %URL%
  pause
  exit /b 1
)

start "" "%URL%"
endlocal
exit /b 0
