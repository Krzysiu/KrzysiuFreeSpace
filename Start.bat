@echo off
cd /d "%~dp0"
python KrzysiuFreeSpace.pyw
if errorlevel 1 pause
