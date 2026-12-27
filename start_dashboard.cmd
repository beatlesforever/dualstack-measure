@echo off
setlocal
cd /d "%~dp0"
set "URL=http://127.0.0.1:8765"
set "CHECK=curl.exe --noproxy 127.0.0.1 --silent --fail --output NUL"

%CHECK% %URL%/api/health && (
    start "" "%URL%/"
    exit /b 0
)

echo Starting %URL%/ - keep this window open while using the dashboard.
start "" /b cmd.exe /d /c "%CHECK% --retry-connrefused --retry 30 --retry-delay 1 %URL%/api/health && start %URL%/"
".venv\Scripts\python.exe" -X utf8 -m uvicorn dualstack.platform.api:app --host 127.0.0.1 --port 8765
if errorlevel 1 pause

