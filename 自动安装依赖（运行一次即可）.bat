@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title PulseCast 安装依赖

set "PY="
for %%V in (-3.11 -3.12 -3.13 -3.14 -3.10) do (
    if not defined PY (
        for /f "delims=" %%I in ('py %%V -c "import sys, tkinter; print(sys.executable)" 2^>nul') do set "PY=%%I"
    )
)
if not defined PY (
    for %%P in (
        "%LocalAppData%\Programs\Python\Python311\python.exe"
        "%LocalAppData%\Programs\Python\Python312\python.exe"
        "%LocalAppData%\Programs\Python\Python313\python.exe"
        "%LocalAppData%\Programs\Python\Python314\python.exe"
        "%LocalAppData%\Programs\Python\Python310\python.exe"
        "C:\Python311\python.exe"
        "C:\Python312\python.exe"
    ) do (
        if not defined PY if exist %%P (
            %%P -c "import tkinter" >nul 2>nul && set "PY=%%~fP"
        )
    )
)
if not defined PY (
    for /f "delims=" %%I in ('python -c "import sys, tkinter; print(sys.executable)" 2^>nul') do set "PY=%%I"
)

if not defined PY (
    echo [错误] 未找到带 tkinter 的 Python 3.10+ 解释器。
    echo        请先安装 Python 3.11 64 位，安装时勾选 "tcl/tk and IDLE"。
    echo.
    pause
    exit /b 1
)

echo 使用 Python：%PY%
echo 正在安装运行依赖：pillow、bleak ...
"%PY%" -m pip install --disable-pip-version-check pillow bleak -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 (
    echo.
    echo 镜像源安装失败，尝试使用 Python 官方源 ...
    "%PY%" -m pip install --disable-pip-version-check pillow bleak
)

echo.
"%PY%" -c "import tkinter, PIL, bleak" >nul 2>nul
if errorlevel 1 (
    echo [失败] 依赖尚未安装完整，请检查网络后重新运行本脚本，或手动执行：
    echo        "%PY%" -m pip install pillow bleak
) else (
    echo [完成] 依赖已就绪，现在可以双击“启动 PulseCast 图形控制台.bat”运行。
)
echo.
pause
exit /b 0
