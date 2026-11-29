@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PY=python"
where py >nul 2>nul && set "PY=py -3"

echo 正在安装打包工具...
%PY% -m pip install -r requirements.txt pyinstaller
if errorlevel 1 (
  echo [错误] 安装失败。
  pause
  exit /b 1
)

echo.
echo 正在打包单文件 exe...
%PY% -m PyInstaller --noconfirm --clean --onefile ^
  --name CS2WorkshopManager ^
  --add-data "templates;templates" ^
  --add-data "static;static" ^
  app.py
if errorlevel 1 (
  echo [错误] 打包失败。
  pause
  exit /b 1
)

echo.
echo 完成：dist\CS2WorkshopManager.exe
echo 可以把 exe 单独复制到任意目录运行；config.json、data、backups 会生成在 exe 旁边。
pause
