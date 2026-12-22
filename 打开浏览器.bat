@echo off
chcp 65001 >nul
set "PYW=%~dp0runtime\pythonw.exe"
if not exist "%PYW%" set "PYW=pythonw"
start "" "%PYW%" "%~dp0browser.py"
