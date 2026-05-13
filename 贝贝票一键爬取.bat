@echo off
chcp 936 >nul 2>&1
title beibeipiao
color 0A

echo ============================================
echo   beibeipiao spider
echo ============================================
echo.

cd /d "%~dp0"
echo cwd: %CD%
echo.

echo [1] smart run
echo [2] force full
echo [3] daemon 4h
echo [4] exit
echo.
set /p c=choose: 

if "%c%"=="1" python "点恰重云\smart_run.py"
if "%c%"=="2" python "点恰重云\smart_run.py" --force
if "%c%"=="3" python "点恰重云\smart_run.py" --daemon
if "%c%"=="4" exit

echo.
pause
