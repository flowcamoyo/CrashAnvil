@echo off
cd /d "%~dp0"
if errorlevel 1 exit /b %errorlevel%
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" main.py
) else (
    python main.py
)
exit /b %errorlevel%
