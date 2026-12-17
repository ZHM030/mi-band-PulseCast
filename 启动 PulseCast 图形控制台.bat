@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title PulseCast 心率工坊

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
    echo        请安装 Python 3.11 64 位（安装时勾选 "tcl/tk and IDLE"），
    echo        然后双击“自动安装依赖（运行一次即可）.bat”。
    echo.
    pause
    exit /b 1
)

"%PY%" -c "import tkinter, PIL, bleak" >nul 2>nul
if errorlevel 1 (
    echo [提示] 当前 Python 缺少运行依赖：%PY%
    echo        请先双击运行“自动安装依赖（运行一次即可）.bat”，完成后再启动。
    echo.
    pause
    exit /b 1
)

set "PYW=%PY:python.exe=pythonw.exe%"
if exist "%PYW%" (
    start "" "%PYW%" "%~dp0run_gui.py"
) else (
    start "" "%PY%" "%~dp0run_gui.py"
)
exit /b 0
