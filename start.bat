@echo off
rem Idea Council - double-click to start (runs start.ps1; Ctrl+C or closing the window stops it)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1"
pause
