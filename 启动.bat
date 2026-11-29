@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PY=python"
where py >nul 2>nul && set "PY=py -3"

%PY% --version >nul 2>nul
if errorlevel 1 (
  echo.
  echo [错误] 没有找到 Python 3。
  echo 请先从 https://www.python.org/downloads/ 安装 Python 3.10 或更高版本，
  echo 安装时勾选 "Add Python to PATH"，然后重新双击本文件。
  echo.
  pause
  exit /b 1
)

%PY% -c "import flask" >nul 2>nul
if errorlevel 1 (
  echo 正在安装运行依赖 Flask...
  %PY% -m pip install -r requirements.txt
  if errorlevel 1 (
    echo.
    echo [错误] 依赖安装失败，请检查网络后重试。
    pause
    exit /b 1
  )
)

echo.
echo 正在启动 CS2 工坊地图管理器...
echo 关闭本窗口即可停止程序。
echo.
%PY% app.py
if errorlevel 1 pause
