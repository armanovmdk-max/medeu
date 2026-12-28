@echo off
setlocal
chcp 65001 >nul
title AI Audit
if not exist "%~dp0scripts\start.ps1" (
  echo Сначала распакуйте архив: правая кнопка по файлу, "Извлечь все". Затем откройте папку и запустите START.
  pause
  exit /b 1
)
rem started from PowerShell 7, the old PowerShell would look for its commands in the wrong folder
set "PSModulePath="
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start.ps1" %*
if errorlevel 1 (
  if not defined CI pause
  exit /b 1
)
