@echo off
rem Starts Jarvis in the background (no console window). Quit: right-click the panel.
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" "jarvis.py"
