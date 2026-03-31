@echo off
chcp 65001 >nul
taskkill /f /im python.exe >nul 2>&1
taskkill /f /im pythonw.exe >nul 2>&1
echo.
echo  米家插座控制台已关闭。
echo.
timeout /t 3 /nobreak >nul
