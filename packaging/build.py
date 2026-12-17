"""一键构建 PulseCast Windows 安装包。

步骤：
  1. 生成应用图标 pulsecast/assets/pulsecast.ico（心形 logo，与窗口图标一致）
  2. PyInstaller 按 PulseCast.spec 打包 onedir 便携版 → dist/PulseCast/
  3. Inno Setup 6 按 packaging/PulseCast.iss 编译安装包 → dist/PulseCast-Setup-<版本>.exe

环境要求：
  - Python 3.11 64 位 + pillow、bleak、pyinstaller（`pip install pillow bleak pyinstaller`）
  - Inno Setup 6.7+（https://jrsoftware.org/isdl.php），ISCC.exe 位于常见安装路径或加入 PATH；
    也可通过环境变量 ISCC 指定 ISCC.exe 路径。

用法：
    python packaging/build.py
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pulsecast import __version__  # noqa: E402


def run(cmd: list[str], cwd: Path = ROOT) -> None:
    print(">", " ".join(cmd))
    result = subprocess.run(cmd, cwd=str(cwd))
    if result.returncode != 0:
        raise SystemExit(f"命令失败（退出码 {result.returncode}）：{cmd[0]}")


def find_iscc() -> str | None:
    env = os.environ.get("ISCC", "").strip()
    candidates = [env] if env else []
    candidates += [
        r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        r"C:\Program Files\Inno Setup 6\ISCC.exe",
        str(Path.home() / ".workbuddy" / "tools" / "innosetup6" / "ISCC.exe"),
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return c
    return shutil.which("ISCC") or shutil.which("iscc")


def check_versions() -> None:
    iss = (ROOT / "packaging" / "PulseCast.iss").read_text(encoding="utf-8-sig")
    m = re.search(r'^#define\s+MyAppVersion\s+"([^"]+)"', iss, re.M)
    if not m or m.group(1) != __version__:
        raise SystemExit(
            f"版本号不一致：pulsecast/__init__.py = {__version__}，"
            f"packaging/PulseCast.iss = {m.group(1) if m else '未找到'}；请先同步 MyAppVersion。"
        )


def main() -> int:
    check_versions()
    for mod in ("PIL", "bleak", "PyInstaller"):
        try:
            __import__(mod)
        except ImportError:
            raise SystemExit(f"缺少构建依赖 {mod}，请先执行：pip install pillow bleak pyinstaller")

    # 1) 生成图标
    run([sys.executable, str(ROOT / "packaging" / "make_icon.py")])

    # 2) PyInstaller 打包
    shutil.rmtree(ROOT / "dist" / "PulseCast", ignore_errors=True)
    shutil.rmtree(ROOT / "build" / "pyinstaller", ignore_errors=True)
    run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--workpath", str(ROOT / "build" / "pyinstaller"),
        "--distpath", str(ROOT / "dist"),
        str(ROOT / "PulseCast.spec"),
    ])
    app_dir = ROOT / "dist" / "PulseCast"
    if not (app_dir / "PulseCast.exe").is_file():
        raise SystemExit("PyInstaller 未生成 dist/PulseCast/PulseCast.exe")
    print(f"便携版完成：{app_dir}")

    # 3) Inno Setup 安装包
    iscc = find_iscc()
    if not iscc:
        print("未找到 Inno Setup（ISCC.exe），跳过安装包；请安装 Inno Setup 6.7+ 或设置 ISCC 环境变量后重试。")
        return 1
    run([iscc, str(ROOT / "packaging" / "PulseCast.iss")])
    setup = ROOT / "dist" / f"PulseCast-Setup-{__version__}.exe"
    if not setup.is_file():
        raise SystemExit("Inno Setup 未生成安装包")
    print(f"安装包完成：{setup}（{setup.stat().st_size / 1024 / 1024:.1f} MB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
