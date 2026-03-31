@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在打包...
python -m PyInstaller build.spec --noconfirm --clean
if %errorlevel% equ 0 (
    echo.
    echo 打包成功！EXE 文件位置：
    echo   dist\米家插座控制台.exe
    echo.
    echo 可以将 EXE 复制到任意目录运行。
) else (
    echo 打包失败，请检查错误信息。
)
pause
