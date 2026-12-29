<p align="center">
  <img src="src/timerliner/web/static/logo.svg" alt="Timerliner" width="76" height="76">
</p>

<h1 align="center">Timerliner</h1>

<p align="center">
  以 <strong>OpenTimelineIO (OTIO)</strong> 为中枢的时间线格式互转工具<br>
  在 DaVinci Resolve、剪映、Premiere Pro、Final Cut Pro、EDL / AAF 之间自由转换时间线
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.9%2B-3776AB?style=flat-square&logo=python&logoColor=white">
  <img alt="Platform" src="https://img.shields.io/badge/Platform-Windows%20%7C%20macOS-555?style=flat-square">
  <img alt="Core" src="https://img.shields.io/badge/Core-OpenTimelineIO-2ea44f?style=flat-square">
</p>

---

## 核心亮点

- **全格式互转**：支持 FCPXML、Premiere / DaVinci / FCP7 XML（`xmeml`）、`DRT` / `DRP` / `DRA`、`PRPROJ`、`EDL`、`AAF`、剪映 `.jypack` 与草稿文件夹、以及 `OTIO` / `OTIOZ`。
- **开箱即用**：无需手动配置环境。启动时自动检查依赖，缺失时会在项目内创建 `.venv` 并安装所需包，不污染系统 Python。
- **Web 控制台 + 命令行**：既可以双击脚本用可视化界面操作，也可以在终端或 Python 脚本中批量调用。
- **智能素材重链与封包**：打包 `.otioz` / `.dra` 时自动查找并封包素材；支持缩略图预览、文件搜索视图（列表 / 大中小图标）、实时扫描进度和弱匹配属性对比确认（含时间码、帧率、编码等）。
- **剪映 & DaVinci Resolve 深度适配**：
  - 离线读取剪映加密草稿与 `.jypack`；
  - 写出 `.otioz` 时支持「剪映优化」与「官方标准」双模式切换；
  - 兼容 DaVinci Resolve 21 多帧率/多分辨率工程的 `DRT` / `DRP` / `DRA`、`FCPXML` 目录包（含 `01:00:00:00` 起始时间码与音频轨识别）；
  - `.otioz` / `.jypack` 转写出新 `.otioz` 时自动保留包内嵌媒体。

---

## 快速开始

### 方式一：打开 Web 控制台（推荐）

- **macOS**：双击 `scripts/start.command`（或在终端运行 `./scripts/start.command`）
- **Windows**：双击 `scripts/start.bat`

启动后会自动打开浏览器（默认地址 `http://127.0.0.1:8790/`）。  
停止服务：`scripts/stop.command` / `scripts/stop.bat`；查看状态：`scripts/status.command` / `scripts/status.bat`。

### 方式二：命令行直接转换

```bash
# 输入和输出格式按扩展名或内容自动识别
python -m timerliner convert input.fcpxml output.otio

# DaVinci Resolve 工程 / 时间线 -> 剪映优化 OTIOZ（自动封包素材）
python -m timerliner convert input.drt output.otioz

# 剪映草稿文件夹 / .jypack -> DaVinci Resolve 可用格式
python -m timerliner convert demo.jypack timeline.otio
python -m timerliner convert demo.jypack timeline.xml

# 查看所有支持的格式与别名
python -m timerliner formats
```

> 可选依赖：若希望使用「按内容匹配候选素材」与「Web 缩略图预览」，请安装 `ffmpeg`（`ffprobe` / `ffmpeg`）。macOS 可运行 `brew install ffmpeg`；未安装时工具仍可正常运行，仅界面显示占位图标。

---

## 支持的格式

| 格式 | 说明 | 读 | 写 | 备注 |
|---|---|:---:|:---:|---|
| **OTIO / OTIOZ** | OpenTimelineIO JSON 与交换包 | ✅ | ✅ | `.otioz` 支持「剪映优化 / 官方标准」双模式 |
| **FCPXML** | Final Cut Pro X（1.7–1.11，含 `.fcpxmld` / 目录包） | ✅ | ✅ | 默认写 `1.7`；兼容 Resolve 导出的 `tcStart` 与音频 lane |
| **XML (`xmeml`)** | Premiere / DaVinci / FCP7 通用 XML | ✅ | ✅ | 自动识别来源软件并按特性映射 |
| **DRT** | DaVinci Resolve 时间线归档 | ✅ | ✅ | 自动读取序列帧率与 `01:00:00:00` 起点时间码 |
| **DRP** | DaVinci Resolve 工程归档 | ✅ | ✅* | 写出需 `--template-drp` 模板工程 |
| **DRA** | DaVinci Resolve 项目存档（含 `MediaFiles/`） | ✅ | ✅* | 读时自动重链随包媒体；写出需 `--template-drp` |
| **PRPROJ** | Adobe Premiere Pro 工程 | ✅ | 实验性 | gzip XML 对象图 |
| **EDL** | CMX3600（兼容 `.edr`） | ✅ | ✅ | 统一使用 CRLF；无帧率时可用 `--fps` 指定 |
| **AAF** | Avid AAF 基础 Composition | ✅ | ✅ | 基于 `pyaaf2` |
| **JYPACK / 剪映草稿** | `.jypack`、草稿文件夹、`draft_info.json` / `draft_content.json` | ✅ | 只读 | 支持加密草稿离线解密及包内 XML/素材提取 |

---

## Web 控制台主要功能

- **任务模式**：格式转换（Convert）、结构摘要（Inspect）、JYPACK 解包（Extract）。
- **直观的目标格式选择**：直接选择输出格式，自动识别输入文件并提示不兼容项（如同格式、写 `.drp` 缺模板、EDL 缺帧率）。
- **OTIOZ 双模式**：目标格式选 `otioz` 时可勾选「剪映优化」（默认开启，按剪映协议裁剪以保证导入可用），取消勾选则按官方标准完整保留效果、转场、标记与原帧率。
- **来源包选项**：输入 `.jypack` / `.dra` / 剪映草稿时自动检测多时间线与随包素材，支持选择导出单条或全部时间线、按需提取所选时间线用到的素材。
- **素材链接与搜索视图**：
  - 缺失素材时弹窗提示，支持自动按文件名与内容特征候选重链；
  - 内置文件搜索视图，支持 **列表 / 大图标 / 中图标 / 小图标** 四种布局与实时扫描进度；
  - 弱匹配候选会弹出对比窗口，逐项高亮比对帧数、时长、帧率、分辨率、编码与时间码，确认后再纳入封包。
- **跨平台原生交互**：自动调用 Windows / macOS 原生文件选择器与「打开输出位置」，支持深色 / 浅色主题切换。

---

## 常用命令行示例

```bash
# 查看时间线 / 工程结构摘要（JSON）
python -m timerliner inspect input.drp

# 列出多时间线工程中的所有序列
python -m timerliner timelines input.drp

# 识别 XML 来源软件（Premiere / Resolve / FCP7 / FCPX）
python -m timerliner detect input.xml

# 写出官方标准 OTIOZ（关闭剪映优化）
python -m timerliner convert input.otio output.otioz --no-jianying

# 写出 DRP（提供真实 Resolve 模板）
python -m timerliner convert input.otio output.drp --template-drp base.drp

# 从剪映 JYPACK 导出时间线并提取引用素材
python -m timerliner jypack list demo.jypack
python -m timerliner jypack inspect demo.jypack
python -m timerliner jypack extract demo.jypack out/
python -m timerliner convert demo.jypack out.fcpxml --extract-media

# 依赖检查与修复
python launcher.py --check
python launcher.py --fix

# 后台启停 Web 控制台
python -m timerliner ui --detach
python -m timerliner ui --status
python -m timerliner ui --stop
```

常用参数一览：

| 参数 | 说明 |
|---|---|
| `--from` / `--to` | 显式指定输入 / 输出格式 |
| `--fps` | 指定读取帧率（如 EDL）或覆盖输出时间线帧率 |
| `--timeline-index` | 从多时间线 `DRT` / `DRP` / `DRA` / `FCPXML` 中选择序号（从 0 开始） |
| `--jypack-timeline` | 选择 JYPACK 时间线序号，或传 `all` 全部导出 |
| `--fcpxml-version` | 指定写出 FCPXML 版本（`1.7`–`1.11`，默认 `1.7`） |
| `--template-drp` | 写 `.drp` / `.dra` 所需的 Resolve 模板工程 |
| `--copy-media` / `--no-copy-media` | 封包或跳过随包媒体（`.otioz` / `.dra` 默认开启） |
| `--relink-dir <目录>` | 额外搜索缺失素材的目录，可重复指定 |
| `--relink-weak` | 允许自动采用按内容特征匹配的弱候选（默认仅自动匹配精确文件名） |
| `--no-jianying` | 写 `.otioz` 时关闭剪映优化，改按官方标准完整输出 |
| `--approx` | 剪映优化模式下启用实验性近似（变速曲线→常量、轨道标记→片段标记等） |
| `--extract-media` | 剪映输入时把所选时间线引用的素材输出到 `<时间线名>_clips/` |

---

## Python API

```python
from timerliner.formats import read_timeline, write_timeline
from timerliner.formats.base import Options

tl = read_timeline("input.fcpxml")
write_timeline(tl, "output.otioz", "otioz", Options(copy_media=True, jianying=True))
```

---

## 常见问题

- **为什么写 `.drp` / `.dra` 需要 `--template-drp`？**  
  Resolve 工程文件包含大量无法由 OTIO 凭空构造的专有表结构，基于真实工程模板替换时间线才能被 Resolve 正常打开。
- **为什么不能直接写出剪映草稿文件夹或 `.jypack`？**  
  当前仅支持读取剪映草稿 / `.jypack`；从其他软件转入剪映请输出为 **`.otioz`（剪映优化模式）**。
- **Windows / macOS 跨平台路径怎么处理？**  
  `pathspec` 模块统一处理盘符路径、UNC、POSIX 路径和 `file://` URL；原路径在新机器上不存在时，可通过「素材链接」或 `--relink-dir` 重链。
- **如何运行测试？**  
  ```bash
  .venv/bin/python -m pip install -r config/requirements-dev.txt
  .venv/bin/python -m pytest -q
  ```

---

## 延伸阅读

- [完整功能与协议边界说明](docs/FEATURES.md)
- [剪映 OTIOZ 协议整理](docs/jianying-otioz-protocol.md)
- [剪映 OTIO V1.0.0 完整协议文档](docs/jianying-otio-v1.0.0-full.md)
