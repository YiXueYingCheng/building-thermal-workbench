@echo off
setlocal
title Building Thermal Environment Workbench - Create Shortcut
powershell.exe -NoProfile -File "%~dp0scripts\create_shortcut.ps1" %*
if errorlevel 1 (pause & exit /b 1)
endlocal
