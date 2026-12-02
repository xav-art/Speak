@echo off
if exist "%~dp0Speak.exe" (
    start "" "%~dp0Speak.exe"
) else (
    start "" wscript.exe "%~dp0Speak.vbs"
)
