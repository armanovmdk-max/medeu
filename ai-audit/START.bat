@echo off
chcp 65001 >nul
title AI Audit
if not exist "%~dp0scripts\start.ps1" (
  echo Сначала распакуйте архив: правая кнопка по файлу, "Извлечь все". Затем откройте папку и запустите START.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start.ps1" %*
if errorlevel 1 (
  if not defined CI pause
  exit /b 1
)
