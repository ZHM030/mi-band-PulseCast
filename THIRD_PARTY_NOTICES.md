# 第三方声明 / Third-Party Notices

PulseCast 心率工坊是独立的 Python 实现，以 GNU General Public License v3.0（GPL-3.0，或更高版本）发布，Copyright (C) 2026 ZHM030，许可全文见 [LICENSE](LICENSE)。以下项目的工作在协议研究、功能设计或兼容性参考中被致谢；其版权与许可声明如下（MIT 许可与 GPL-3.0 兼容）。

## Tnze/miband-heart-rate

- 仓库：https://github.com/Tnze/miband-heart-rate
- 版权：Copyright (c) 2023 Tnze
- 许可：MIT License
- 说明：PulseCast 的 BLE 心率接收实现（包括旧款小米手环 `0x0157` 厂商广播，以及小米手环 10 的标准心率服务 `0x180D` → 订阅 `0x2A37` 通知的 GATT 流程）参考了该项目的公开实现思路与协议说明（尤其是 `Support MiBand 10` 提交）。本仓库为独立的 Python 代码实现，不包含该项目的 Rust 源码或预编译二进制文件。

以下为该项目的 MIT 许可原文：

```text
MIT License

Copyright (c) 2023 Tnze

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## 随安装包分发的运行依赖

安装包与便携版内置以下第三方组件（均位于安装目录的 `_internal` 中），版权归各自作者所有，许可均为宽松型且与 GPL-3.0 兼容：

| 组件 | 用途 | 许可证 |
| --- | --- | --- |
| Python 3.11 运行时 | 解释器与标准库 | PSF-2.0 |
| Tcl/Tk | 桌面界面（Tkinter） | BSD-style（Tcl/Tk License） |
| Pillow | 图片绘制与图标缩放 | MIT-CMU（HPND） |
| bleak | BLE 广播扫描与 GATT 订阅 | MIT |
| pywinrt（winrt-*） | Windows 蓝牙 WinRT 绑定 | MIT |
| websockets | 本地实时推送 | BSD-3-Clause |

上述组件的完整许可文本随其发行包附带，可在各项目仓库或 PyPI 页面查阅。
