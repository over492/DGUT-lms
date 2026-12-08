@echo off
chcp 65001 >nul
setlocal

echo [1/3] 准备打包环境...
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv || goto :fail
)
".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check pyinstaller || goto :fail

echo [2/3] 清理旧产物...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist DGUT-LMS.spec del /q DGUT-LMS.spec

echo [3/3] 开始打包（单文件）...
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --windowed ^
    --name DGUT-LMS --onefile ^
    --icon assets\icon.ico --add-data "assets\icon.ico;assets" ^
    main.py || goto :fail

echo.
echo 完成：dist\DGUT-LMS.exe
goto :eof

:fail
echo.
echo 打包失败，请检查上方输出。
exit /b 1
