@echo off
rem One-click launcher for Windows: standalone Orbit orb and voice.
rem Installs the missing Python packages on the first run.
setlocal
cd /d "%~dp0"

set "NEED_INSTALL=0"
if not exist ".venv\Scripts\python.exe" (
  set "NEED_INSTALL=1"
) else (
  ".venv\Scripts\python.exe" -c "import ultron.ultron_orbit, ultron.ultron_desktop, playwright, docx, pdfplumber, reportlab, openpyxl, pptx" >nul 2>nul
  if errorlevel 1 set "NEED_INSTALL=1"
)

if "%NEED_INSTALL%"=="1" (
  where uv >nul 2>nul
  if errorlevel 1 (
    echo Ultron is not installed yet.
    echo Install uv from https://docs.astral.sh/uv/getting-started/installation/
    echo Then run Start Ultron Orb.cmd again.
    pause
    exit /b 1
  )
  echo Setting up Ultron for the first time...
  call uv sync --no-dev --extra desktop --extra ultron-desktop --extra browser --extra channel-twilio
  if errorlevel 1 (
    echo Setup failed. Check the error above and try again.
    pause
    exit /b 1
  )
)

start "" ".venv\Scripts\pythonw.exe" -m ultron.ultron_orbit
endlocal
