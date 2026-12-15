@echo off
chcp 65001 > nul
:: 使用带 tkinter 的 Python 3.12 打包；库存 CSV 和图片不会打入 exe。
py -3.12 -m PyInstaller --noconfirm --clean --onefile --windowed --noconsole ^
--name "喵数仓记" ^
--icon=application-note.ico ^
reminder_app.py

if errorlevel 1 (
    echo.
    echo 构建失败，请检查 Python 3.12、Pillow 和 PyInstaller 是否已安装。
    pause
    exit /b 1
)

echo.
echo 构建完成！可执行文件位于 dist 目录下
echo 文件名称：喵数仓记.exe
echo.
pause