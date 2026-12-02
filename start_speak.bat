@echo off
rem Starts Speak silently via the native desktop host or pythonw.exe.
if exist "%~dp0Speak.exe" (
    start "" "%~dp0Speak.exe"
) else (
    start "" wscript.exe "%~dp0Speak.vbs"
)
