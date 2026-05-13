@echo off
chcp 65001 >nul
echo ============================================================
echo   开启系统代理 - mitmproxy 127.0.0.1:8080
echo ============================================================
echo.

reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyEnable /t REG_DWORD /d 1 /f >nul 2>&1
reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyServer /t REG_SZ /d "127.0.0.1:8080" /f >nul 2>&1
reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyOverride /t REG_SZ /d "localhost;127.*;10.*;172.16.*;172.17.*;172.18.*;172.19.*;172.20.*;172.21.*;172.22.*;172.23.*;172.24.*;172.25.*;172.26.*;172.27.*;172.28.*;172.29.*;172.30.*;172.31.*;192.168.*" /f >nul 2>&1

echo [OK] 系统代理已设置为 127.0.0.1:8080
echo.
echo 接下来:
echo   1. 确保 mitmdump 正在运行 (mitmdump -s capture_wechat.py -p 8080)
echo   2. 在浏览器打开 http://mitm.it 安装证书
echo   3. 在微信中打开目标网页
echo.
echo 完成后运行 restore_proxy.bat 关闭代理
echo.
pause
