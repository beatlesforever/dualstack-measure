@echo off
cd /d "%~dp0"
echo Open http://127.0.0.1:8765 in your browser.
".venv\Scripts\python.exe" -X utf8 -m uvicorn dualstack.platform.api:app --host 127.0.0.1 --port 8765
pause

