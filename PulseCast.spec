# -*- mode: python ; coding: utf-8 -*-
"""PulseCast 打包配置（PyInstaller 6.x，Windows x64）。

由 `python packaging/build.py` 调用；也可手动执行：
    python -m PyInstaller --noconfirm --clean PulseCast.spec
产物：dist/PulseCast/PulseCast.exe（onedir 便携版，含全部依赖、web/ 与 assets/）。
"""

from PyInstaller.utils.hooks import collect_all

# 静态资源：打包到 _internal/web 与 _internal/pulsecast/assets（运行时由 pulsecast.paths.resource_dir 定位）
datas = [("web", "web"), ("pulsecast/assets", "pulsecast/assets")]
binaries = []
hiddenimports = []

# bleak 通过动态 import 加载 winrt / 各平台后端，需完整收集；winrt 为命名空间包，也需显式收集
tmp_ret = collect_all("bleak")
datas += tmp_ret[0]
binaries += tmp_ret[1]
hiddenimports += tmp_ret[2]
tmp_ret = collect_all("winrt")
datas += tmp_ret[0]
binaries += tmp_ret[1]
hiddenimports += tmp_ret[2]

# 排除本机环境里与本程序无关、但可能被误收集的大型库（numpy 约 42MB、pywin32 约 7MB）
EXCLUDES = [
    "numpy",
    "win32com", "pythoncom", "pywintypes", "win32api", "win32", "Pythonwin", "pywin",
    "win32gui", "win32ui", "win32con", "win32file", "win32process", "win32event",
    "win32evtlog", "win32evtlogutil", "win32traceutil", "win32service", "win32serviceutil",
    "win32print", "win32clipboard", "win32net", "win32security", "win32crypt",
    "win32pdh", "win32timezone", "win32ts", "win32wnet", "win32inet",
]

a = Analysis(
    ["run_gui.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PulseCast",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=["pulsecast/assets/pulsecast.ico"],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="PulseCast",
)
