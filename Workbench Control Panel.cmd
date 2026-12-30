@echo off
title Building Thermal Environment Workbench - Control Panel
setlocal
cd /d "%~dp0"
if not exist "building-workbench-next\config.json" copy /y "building-workbench-next\config.example.json" "building-workbench-next\config.json" >nul
set "panel_python=python.exe"
set "panel_window=pythonw.exe"
if exist ".venv\Scripts\python.exe" (
  set "panel_python=.venv\Scripts\python.exe"
  set "panel_window=.venv\Scripts\pythonw.exe"
)
"%panel_python%" -B -c "import tkinter"
if errorlevel 1 (
  echo The control panel needs Python with Tcl/Tk. See docs\START_AND_RECOVER.md.
  pause
  exit /b 1
)
start "" "%panel_window%" -B -X utf8 "building-workbench-next\control_panel.py"
