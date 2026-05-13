@echo off
chcp 65001 >nul
echo ============================================================
echo   关闭系统代理
echo ============================================================
echo.

reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyEnable /t REG_DWORD /d 0 /f >nul 2>&1

echo [OK] 系统代理已关闭
echo.
pause
