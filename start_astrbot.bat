@echo off
setlocal
chcp 65001 >nul
title AstrBot

cd /d "%~dp0"

rem Default startup now includes a zero-message Gate 3D readiness monitor.
rem User arguments are still forwarded, for example: -StopExisting.
powershell -NoProfile -ExecutionPolicy Bypass -File ".\start_astrbot.ps1" -Gate3DPreflight %*
set "EXIT_CODE=%ERRORLEVEL%"

if "%~1"=="" (
    echo.
    echo AstrBot has stopped. Press any key to close this window.
    pause >nul
)

exit /b %EXIT_CODE%
