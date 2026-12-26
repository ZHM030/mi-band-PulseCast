# PulseCast 心率工坊

手环 / 手表心率广播接收与直播叠加控制台：在 Windows 上接收支持低功耗蓝牙（BLE）心率广播的手环与手表，实时通过网页展示并可直接作为 OBS 浏览器源，同时兼容 HRCounter 的 JSON 心率源。自带图形化控制台、6 种版式的可定制直播叠加页面、桌面透明悬浮窗与运动记录报告。

> **适用设备：兼容绝大部分支持蓝牙心率广播（BLE Heart Rate Broadcast）的手环与手表。**
> - **实测支持**：小米手环 4 / 5 / 6 / 7、小米手环 10、小米手环 11；小米手环 9 更新固件后支持；以及部分支持蓝牙心率广播的华为手环。
> - **小米手环 4–7**：读取 BLE 厂商广播（Company ID `0x0157`，第 4 字节为心率）。
> - **广播标准心率服务 `0x180D` 的设备**（小米手环 9 更新固件后、10、11、部分华为手环及其他支持标准心率广播的手环 / 手表）：自动发现后建立 GATT 连接并订阅心率测量特征 `0x2A37` 通知（与上游 [Support MiBand 10](https://github.com/Tnze/miband-heart-rate/commit/3885b84) 的做法一致），无需手动配对；广播中携带 `0x180D` Service Data 的设备也可直接解析心率。两种方式自动择一生效。
> - 其他品牌支持标准 BLE 心率广播（`0x180D`）的手环 / 手表通常也可使用，但各品牌固件的广播方式存在差异，以实际扫描与连接结果为准；小米手环 1–3 不在支持范围内。
> 系统要求：Windows 10 / 11（64 位），支持 BLE 4.0+ 的蓝牙适配器。

## 主要功能

- **实时心率接收**：自动识别附近发出心率广播的手环 / 手表：小米手环 4–7 等走厂商广播 `0x0157`；广播标准心率服务 `0x180D` 的设备（小米手环 9 更新固件后、10、11 及部分华为手环等）自动建立 GATT 连接并订阅 `0x2A37` 通知；也可手动指定 MAC 地址；支持演示模式（无手环时用模拟数据预览页面）。
- **桌面透明悬浮窗**：在左侧“实时心率”卡片打开“桌面悬浮窗”开关，即可在桌面显示透明悬浮窗，样式与直播页面实时同步（6 种版式、配色、字号、字体、渐变、背景与显示元素开关）；Windows 下采用逐像素 Alpha 分层窗口（非色键抠图），文字、圆角卡片、环形与曲线边缘平滑抗锯齿，透明版式使用与网页一致的半透明底色和柔和投影；支持拖动移动（多显示器下可拖到任意一块屏幕，位置与尺寸自动保存并在下次启动恢复）、右下角手柄缩放（160×80–1280×900），卡片与悬浮窗均可切换“窗口置顶”；鼠标悬停时悬浮窗右上角显示“置顶 / 锁定”快捷按钮（锁定后禁止拖动与缩放），右键菜单可恢复默认大小或隐藏；悬停与点击由系统光标 / 按键状态轮询驱动，整窗矩形内（含透明版式的透明区域）均可命中，按钮与右下角缩放手柄稳定可用。
- **直播叠加页面**：内置 8 套主题预设与 6 种展示版式（玻璃卡片 / 纯净叠加 / 极简数字 / 纯数字 / 能量光环 / 心电监护），支持自定义配色、字体字号、显示元素、透明/纯色/渐变背景等；页面默认适合直接作为 OBS 浏览器源叠加。
- **实时心率折线图**：桌面端与网页端共用同一套平滑曲线算法（Fritsch–Carlson 单调三次 Hermite 平滑，节点精确、无过冲），横轴为时间（最近 60 秒），纵轴为 BPM，并标注最新读数；在信号超时时间内即使手环上报稀疏也连续连线、不留断点，实时状态下首尾读数会水平保持到画面两侧，曲线不会回缩露白；每个真实采样点在曲线上以小圆点标注（采样越密圆点越小），最新点轻微强调，不在曲线上叠加数值文字；无数据/信号中断时显示对应提示。
- **可视化页面编辑器**：浏览器打开 `/editor` 实时调整页面配色、版式与显示元素，与桌面控制台双向同步。
- **运动记录**：内置游戏 6 项 + 运动 8 项共 14 个预设，按当前心率源采样统计，结束后生成报告（消耗千卡、平均/最高心率、心率区间分布、有氧/无氧训练效果、运动负荷与近 5 次趋势），历史记录可回看。
- **个人参数**：可录入身高、体重、年龄与静息心率，用于估算最大心率、热量与 TRIMP 训练负荷；支持 BMI 分类预览与持久化。
- **深浅色主题**：内置深色 / 亮色两套调色板，支持“主题：深色 / 亮色 / 跟随系统”按钮循环切换；跟随系统时在 Windows 下自动检测系统亮暗模式。
- **高 DPI 适配**：声明 Windows DPI 感知并按系统缩放比例（100% / 125% / 150% 等）等比缩放字体、间距、自绘图表与窗口尺寸，高分屏下文字与线条保持清晰不糊。
- **运行日志**：完整记录启动、广播、蓝牙接收、设置变更与错误；逐条实时心率日志默认关闭（避免刷屏），可在日志面板右上角“实时心率日志：关 / 开”中切换。
- **HRCounter 兼容源**：默认在 `http://localhost:2548/` 返回 `{"bpm": 心率}` JSON，可直接替代旧版 `TXT.TO.HRCounter.exe`。
- **支持作者**：顶栏“支持作者”按钮弹出微信收款码弹窗（软件完全免费，金额随意）。

## 界面预览

| 深色主题主界面 | 亮色主题主界面 |
| :---: | :---: |
| ![深色主题主界面](screenshots/01-main-dark.png) | ![亮色主题主界面](screenshots/02-main-light.png) |

| 显示设置（亮色） | 运动记录报告 |
| :---: | :---: |
| ![显示设置](screenshots/03-display-light.png) | ![运动记录报告](screenshots/04-workout-report.png) |

| 个人参数弹窗 | 页面编辑器（/editor） |
| :---: | :---: |
| ![个人参数弹窗](screenshots/05-profile-dialog.png) | ![页面编辑器](screenshots/06-page-editor.png) |

| 桌面透明悬浮窗（纯净叠加版式，悬停显示“置顶 / 锁定”与缩放手柄） |
| :---: |
| ![桌面透明悬浮窗](screenshots/07-floating-window.png) |

> 截图由当前版本真实界面生成（演示模式）：涵盖 6 种展示版式、折线图采样点、铺满的报告页（心率区间 5 段舒展撑满）与桌面透明悬浮窗。

## 获取与安装

### 方式一：安装包（推荐）

1. 从本仓库的 [Releases](https://github.com/ZHM030/mi-band-PulseCast/releases/latest) 下载 `PulseCast-Setup-2.1.1.exe`。
2. 双击运行，按向导安装（当前用户安装，**无需管理员权限、无需安装 Python**）；自动创建开始菜单快捷方式，桌面图标可选。
3. 安装完成后启动 **PulseCast 心率工坊**。

安装包已包含全部运行依赖（Python 3.11 运行时、Tk、Pillow、bleak 以及 Windows 蓝牙所需的 winrt 组件）、直播页面与图片资源，离线可用。默认安装目录为 `%LOCALAPPDATA%\Programs\PulseCast`。

- 配置文件 `pulsecast_config.json` 与运动历史 `workout_history.json` 生成在安装目录（`PulseCast.exe` 同目录）。
- 升级安装或卸载时都会保留配置与运动历史；如需完全清理，请卸载后手动删除该目录。
- 安装包未签名，Windows SmartScreen 可能提示“未知发布者”，可核对文件来源后选择“仍要运行”。

### 方式二：便携版

「Releases」附件或源码构建产物 `dist/PulseCast/` 为免安装便携版：保持整个 `PulseCast` 目录结构，双击 `PulseCast.exe` 即可运行（配置与历史记录保存在 exe 同目录）。Releases 中另提供 `PulseCast-2.1.1-win64-portable.zip` 压缩包，解压即可使用。

### 方式三：源码运行

需要 Python 3.11 64 位（安装时勾选 `tcl/tk and IDLE`）：

```bat
pip install pillow bleak
python run_gui.py
```

也可双击 `自动安装依赖（运行一次即可）.bat` 后，双击 `启动 PulseCast 图形控制台.bat`。详细使用步骤见 [`用法看这里.txt`](用法看这里.txt)。

## 快速使用

1. **开启手环蓝牙心率广播**：在小米运动健康、华为运动健康等配套 App 中开启“心率广播”相关开关（不同型号入口略有差异，部分型号位于“手环设置 → 心率广播 / 运动心率广播”，部分型号需要更新固件后才有该选项）。
2. **启动程序**：默认自动启动页面服务（`http://127.0.0.1:3030/`）与 HRCounter 兼容源（`http://localhost:2548/`）。顶栏显示接收与广播状态；左侧“实时心率”卡片实时显示 BPM、区间、折线图与本次统计。
3. **桌面悬浮窗（可选）**：在左侧“实时心率”卡片打开“桌面悬浮窗”开关，悬浮窗按当前显示样式浮在桌面上：拖动任意位置移动（可跨显示器拖到任意一块屏幕，多屏位置自动保存并在下次启动恢复）、拖动右下角手柄缩放；鼠标悬停悬浮窗时右上角显示“置顶 / 锁定”按钮（“窗口置顶”也可在卡片或右键菜单切换），锁定后禁止移动与缩放；右键菜单可恢复默认大小或隐藏悬浮窗。悬停、点击与拖拽通过轮询鼠标位置与按键状态识别，透明区域同样可操作且不会点到下层窗口。
4. **接收设置**：默认自动识别首个发出有效心率的手环 / 手表；也可指定 MAC 地址。信号超时默认 30 秒（可调 5–60 秒）。
5. **OBS 叠加**：在 OBS 中添加“浏览器”来源，URL 填 `http://127.0.0.1:3030/`（页面上“打开显示页”按钮可直接打开）；页面默认透明背景，可在“显示设置”或页面编辑器 `/editor` 中自定义；若信号超时会提示检查手环运动模式与连接。
6. **HRCounter**：已有的 `HRCounter.json` 可继续沿用（FeedLink 为 `http://localhost:2548/`），由 PulseCast 兼容源提供心率数据。
7. **运动记录**：选好预设 → 开始统计 → 结束并生成报告 → 历史记录回看；首次使用建议先点右上角“个人参数”录入身高、体重、年龄与静息心率。

> 使用 PulseCast 后无需再运行旧版 `run.bat`、`miband-heart-rate.exe` 等旧工具，否则会占用 3030 / 2548 端口。旧版工具不随本仓库或安装包提供。

## 数据与配置

- `pulsecast_config.json`：接收（MAC、演示模式、超时）、网络端口、显示设置、界面主题（`appearance.theme`: `dark` / `light` / `system`）、实时心率日志开关（`logging.live_hr`）、桌面悬浮窗（`floating`: `enabled` 显示、`topmost` 置顶、`locked` 锁定、`width` / `height` 逻辑尺寸、`x` / `y` 逻辑位置）与个人参数（`workout.profile`）等，自动生成。
- `workout_history.json`：运动记录历史报告（最多 100 条），自动生成。
- 源码运行时位于项目根目录；安装版位于 `%LOCALAPPDATA%\Programs\PulseCast`；便携版位于 `PulseCast.exe` 同目录。

## 从源码构建安装包

环境要求：Python 3.11 64 位（Windows x64）、[Inno Setup 6.7+](https://jrsoftware.org/isdl.php)。

```bat
pip install pillow bleak pyinstaller
python packaging\build.py
```

`packaging\build.py` 会依次：

1. 运行 `packaging\make_icon.py` 从与窗口图标同源的绘制函数生成 `pulsecast\assets\pulsecast.ico`；
2. 按 `PulseCast.spec` 用 PyInstaller 打包含全部依赖的便携版到 `dist\PulseCast\`；
3. 按 `packaging\PulseCast.iss` 用 Inno Setup 编译安装包 `dist\PulseCast-Setup-2.1.1.exe`。

`ISCC.exe` 位于 Inno Setup 默认安装目录或 PATH 时可直接找到；也可用环境变量 `ISCC` 指定其路径。

## 项目结构

```text
pulsecast/                 核心代码
  receiver.py              BLE 心率接收（小米 4–7 等 0x0157 厂商广播 + 标准 0x180D/0x2A37 心率服务连接通知）
  state.py                 心率历史、统计与运行日志状态
  config.py                配置默认值、校验与持久化
  controller.py            接收 / 广播 / 运动记录生命周期管理
  server.py                HTTP 服务、页面、API、SSE 与 HRCounter 兼容源
  chart.py                 折线平滑与断线分段算法
  floating.py              桌面透明悬浮窗（Pillow 渲染、多屏拖拽/缩放/悬停置顶与锁定）
  themes.py                直播页面主题预设与显示设置
  workout.py               运动记录统计、报告与历史
  gui.py                   桌面控制台（Tkinter）
  workout_ui.py            运动记录页签与个人参数弹窗
  widgets.py               自绘控件与深/亮色调色板
  paths.py                 源码/打包路径解析
  assets/                  收款码图片与应用图标
web/index.html             单文件直播展示页面（含可视化编辑器）
packaging/                 安装包与图标构建脚本
PulseCast.spec             PyInstaller 打包配置
tests/                     自动化测试
screenshots/               界面截图（用于 README 与 Release 说明）
用法看这里.txt             详细使用说明（随安装包附带）
LICENSE                    开源许可证（GPL-3.0）
THIRD_PARTY_NOTICES.md     第三方致谢与许可声明（含 Tnze MIT 原文）
```

## 测试

```bat
python -m unittest tests.test_pulsecast tests.test_gui
```

包含配置校验、BLE 广播解析、折线平滑、运动统计、HTTP/兼容源接口，以及真实 Tk 事件循环下的 GUI 冒烟测试（需可用的桌面会话）。

## 声明

- 本项目为独立的 Python 实现，协议与功能设计参考了 [Tnze/miband-heart-rate](https://github.com/Tnze/miband-heart-rate)（含 `Support MiBand 10` 提交）的相关工作，在此致谢；相关第三方声明见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。
- 本项目以 GNU General Public License v3.0（GPL-3.0，或更高版本；SPDX：`GPL-3.0-or-later`）发布，Copyright (C) 2026 ZHM030，详见 [`LICENSE`](LICENSE)。欢迎学习、修改与分发；再分发修改版时请遵守 GPL 条款，提供完整对应源码并保留署名与第三方声明。
- 本项目为个人开发工具，与小米、华米（Zepp）、华为等厂商无关联；产品名称仅用于说明兼容设备。
- 运动记录中的热量、训练效果（TRIMP）与负荷数据为基于个人参数的估算值，仅供健身参考，不构成医疗建议。
- 软件完全免费；如果它帮助到了你，欢迎通过程序内“支持作者”弹窗扫码支持，金额随意。
