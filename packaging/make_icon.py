"""生成 Windows 应用图标：pulsecast/assets/pulsecast.ico。

图标绘制逻辑与窗口图标一致（pulsecast.widgets.logo_image），
修改心形/配色后重新运行本脚本即可同步 exe 与安装包图标：
    python packaging/make_icon.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    from pulsecast import widgets as W

    img = W.logo_image(256)
    if img is None:
        print("Pillow 不可用，无法生成图标")
        return 1
    out = ROOT / "pulsecast" / "assets" / "pulsecast.ico"
    img.save(out, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
    print(f"已生成图标：{out}（{out.stat().st_size} 字节）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
