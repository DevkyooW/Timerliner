# Timerliner

以 **OpenTimelineIO (OTIO)** 为中枢的时间线格式互转工具：把 FCPXML / Premiere XML / DaVinci XML / FCP7 XML、
PRPROJ、DRT / DRP / DRA、EDL、AAF、剪映 JYPACK 与 OTIO / OTIOZ 两两互转。提供命令行与本地 Web 控制台，
Windows 与 macOS 双端可用。

> 完整功能清单见 [`docs/FEATURES.md`](docs/FEATURES.md)；剪映 OTIO 协议整理见 [`docs/`](docs/)。

## 快速开始

无需手动安装依赖：启动时会自动检查，缺失时自动创建项目内 `.venv` 并安装 `config/requirements.txt`（不污染系统 Python）。

```bash
# 打开 Web 控制台（默认 http://127.0.0.1:8790/）
./scripts/start.command                 # macOS 双击也行；Windows 双击 scripts/start.bat
# 或命令行直接启动（同样会自动检查/修复依赖）
python launcher.py
```

转一个文件（输入/输出格式按扩展名或内容自动识别）：

```bash
python -m timerliner convert input.fcpxml output.otio
```

依赖检查 / 修复可单独执行：`python launcher.py --check`、`python launcher.py --fix`。

## 目录

- [安装](#安装) · [支持的格式](#支持的格式) · [命令行用法](#命令行用法) · [Python API](#python-api)
- [Web 控制台](#web-控制台ui) · [双端兼容](#双端兼容windows--macos) · [格式说明与边界](#格式说明与边界)
- [测试](#测试) · [目录结构](#目录结构) · [已知限制](#已知限制) · [故障排查](#故障排查)

## 支持的格式

| 能力 | 格式 | 方向 |
|---|---|---|
| 1 | **FCPXML 1.7–1.11**（Final Cut Pro X，默认写 1.7） | 读 / 写 |
| 2 | **DRT / DRP**（DaVinci Resolve 时间线 / 工程） | 读 / 写（DRP 写需模板，见下） |
| 2.1 | **DRA**（DaVinci Resolve 项目存档：`project.drp` + `MediaFiles/` 媒体/代理） | 读 / 写（写需模板；自动重链 `MediaFiles`；支持导出所选时间线素材） |
| 3 | **XML**：FCP X XML（FCPXML）、Premiere XML、DaVinci XML、FCP7 XML（xmeml） | 读 / 写，`.xml` 自动识别并按来源软件特性优化 |
| 3.5 | **PRPROJ**（Adobe Premiere Pro 工程 `.prproj`） | 读 / 写（写出为实验性，gzip XML 对象图） |
| 4 | **EDL**（CMX3600，兼容 `.edr` 扩展名）与 **AAF**（基础 Composition，pyaaf2） | 读 / 写 |
| 5 | **JYPACK / 剪映草稿**（`.jypack`、剪映工程草稿文件夹含加密草稿离线解密、`draft_content.json`）读取与 **XML 提取** | 读 / 提取（只读来源） |
| 附 | **OTIO / OTIOZ**（官方标准 / 剪映优化双模式） | 读 / 写 |

> 关于 **EDR**：公开资料中没有名为 EDR 的时间线标准，本工具按 **EDL（CMX3600）** 处理并接受 `.edr` 扩展名。
> 如果你指的是另一种格式，请告知样例文件即可扩展适配器。

## 安装与依赖自动修复

需要 Python 3.9+（Windows / macOS 均可）。**正常无需手动装依赖**：

- 双击 `scripts/start.command` / `scripts/start.bat`，或运行 `python launcher.py` 时，启动器会依据 `config/requirements.txt` 检查 `opentimelineio`、`lxml`、`pyaaf2`（导入名 `aaf2`）、`cryptography` 是否齐全且版本达标；
- 若缺失或版本过低，自动在项目内创建/修复 `.venv` 并安装依赖，然后切换到该虚拟环境启动，不改动系统 Python；
- 直接运行 `python -m timerliner ...` 也内置同样的检查与自动修复逻辑。

需要手动管理时：

```bash
python launcher.py --check                      # 只检查依赖
python launcher.py --fix                        # 只创建/修复 .venv 并安装依赖
python launcher.py --no-fix ui --detach         # 只检查、不自动安装
# 手动安装（可选）：
python3 -m venv .venv
.venv/bin/python -m pip install -r config/requirements.txt
.venv/bin/python -m pip install -r config/requirements-dev.txt   # 跑测试（pytest + requests）
.venv/bin/python -m pytest tests -q
```

macOS 上素材按内容匹配（帧数 / 时长 / 编码）还需要 `ffprobe`：`brew install ffmpeg`（不属于 Python 依赖，需单独安装）。

## 命令行用法

```bash
# 查看格式与别名
python -m timerliner formats

# 通用转换：输入/输出格式默认按扩展名或内容自动识别
python -m timerliner convert input.fcpxml output.otio
python -m timerliner convert input.otio output.fcpxml --fcpxml-version 1.7
python -m timerliner convert input.drp output.otio
python -m timerliner convert input.otio output.xml            # Premiere / DaVinci / FCP7 通用 xmeml
python -m timerliner convert input.xml output.otio            # 自动识别 fcpxml / xmeml
python -m timerliner convert input.drt output.fcpxml
python -m timerliner convert input.otio output.drt
python -m timerliner convert input.otio output.drp --template-drp base.drp
python -m timerliner convert input.otio output.edl --fps 25
python -m timerliner convert input.otio output.aaf
python -m timerliner convert input.otio output.otioz --copy-media
python -m timerliner inspect input.drp                       # 结构化摘要（JSON）

# 剪映 JYPACK
python -m timerliner jypack list demo.jypack                 # 列出容器内文件
python -m timerliner jypack inspect demo.jypack              # 容器 + 草稿摘要（是否加密等）
python -m timerliner jypack extract demo.jypack out/         # 解媒体、草稿 JSON、包内 XML
python -m timerliner jypack xml demo.jypack timeline.fcpxml  # 草稿时间线 -> FCPXML
python -m timerliner jypack xml demo.jypack timeline.xml --xml-format fcp7xml --also-extract-xml

# XML 来源软件识别（Premiere Pro / DaVinci Resolve / Final Cut Pro 7 / FCP X）
python -m timerliner detect input.xml          # 输出 app / label / confidence / signals
python -m timerliner convert input.xml out.otio --xml-source premiere   # 手动指定来源（auto 为自动）

# 多时间线：先列出再选
python -m timerliner timelines input.drp       # 列出所有时间线（序号 / id / 名称 / 帧率 / 时长）

# Web 控制台（后台启动 / 停止 / 查看状态）
python -m timerliner ui --detach               # 后台启动并等待就绪，自动开浏览器
python -m timerliner ui --status
python -m timerliner ui --stop
```

常用参数：

| 参数 | 说明 |
|---|---|
| `--from` / `--to` | 显式指定格式（`fcpxml`、`xml`/`xmeml`、`drt`、`drp`、`edl`、`edr`、`aaf`、`otio`、`otioz`、`jypack` 等） |
| `--fps` | EDL 等无帧率格式的读取帧率；也用于覆盖推断；写 `.otioz` 时作为时间线帧率（统一所有时间值） |
| `--fcpxml-version` | 写 FCPXML 的版本：`1.7`–`1.11`（默认 `1.7`） |
| `--timeline-index` | 多时间线的 DRT/DRP 中选择第 N 条 |
| `--template-drp` | 写 `.drp` 必需：真实 Resolve 工程模板（保留 project.xml 等专有数据） |
| `--copy-media` | 写 `.otioz` / `.dra` 时把引用到的本地素材封包进包内（`.otioz` 的 `media/`、`.dra` 的 `MediaFiles/`）；目标为 otioz / dra 时**默认开启** |
| `--no-copy-media` | 显式关闭封包（只写时间线，不打包素材） |
| `--relink-dir <目录>` | 素材原路径找不到时额外搜索的目录，可重复指定 |
| `--media-map <json或文件>` | 素材链接映射 `{原媒体标识: 本地路径}`（UI 弹窗确认的链接结果），JSON 字符串或 JSON 文件路径 |
| `--relink-weak` | 允许按内容（帧数/时长/帧率/编码器/文件名相似）自动重链；默认只自动采用文件名精确匹配 |
| `--drop-frame` / `--no-drop-frame` | EDL 时间码是否丢帧 |
| `--xml-source` | XML 来源软件：`auto`（自动识别，默认）/ `premiere` / `resolve` / `fcp7` / `fcpx` |
| `--jypack-timeline` | JYPACK 多时间线：`0/1/…` 选一条，`all` 全部导出（`jypack xml` 用 `--timeline`） |
| `--extract-media` | JYPACK 输入时，把所选时间线用到的素材输出到输出同目录的 `<时间线名>_clips/` |
| `--approx` | 实验性近似转换：变速曲线→常量变速、轨道 / 时间线标记→片段标记、不对称转场→对称（写 `.otioz` 剪映优化时生效） |
| `--no-jianying` | 写 `.otioz` 时关闭剪映优化，按 OTIOZ 官方公开标准应转尽转（完整保留 effects / transitions / markers / metadata / 原帧率，不注入剪映专属字段） |

## Python API

```python
from timerliner.formats import read_timeline, write_timeline
from timerliner.formats.base import Options

tl = read_timeline("input.fcpxml")
write_timeline(tl, "output.otio")

# 指定选项
opts = Options(fcpxml_version="1.9", copy_media=True)
write_timeline(tl, "output.fcpxml", "fcpxml", opts)
```

## Web 控制台（UI）

```bash
python -m timerliner ui
# 默认 http://127.0.0.1:8790/   （可指定 --port 8790 --host 127.0.0.1 --data-dir ./.ui-data --no-browser）
```

**启动 / 关停脚本**（位于 `scripts/`，双击可用；统一通过根目录 `launcher.py` 执行）：

| 脚本 | 平台 | 作用 |
|---|---|---|
| `scripts/start.bat` / `scripts/start.command` | Windows / macOS | 检查并自动修复依赖，后台启动服务（`ui --detach`：已运行则直接打开页面）、等待就绪、自动开浏览器；额外参数会透传（如 `--port 8791 --no-browser`） |
| `scripts/stop.bat` / `scripts/stop.command` | Windows / macOS | 停止整个服务（`ui --stop`：先调 `/api/service/shutdown` 优雅关闭，超时按 `ui.pid` 结束进程树） |
| `scripts/status.bat` / `scripts/status.command` | Windows / macOS | 查看服务是否在运行（PID / 端口 / 运行时长） |

脚本设置 `TIMERLINER_NO_PAUSE=1` 时结束时不再暂停（便于自动化调用）。服务把 pid/端口写入 `<data-dir>/ui.pid`，后台日志在 `<data-dir>/ui-server.log`。
启动器优先使用项目内 `.venv`；缺失依赖时自动创建 `.venv` 并按 `config/requirements.txt` 安装，不改动系统 Python。
macOS 脚本解释器优先级：`TIMERLINER_PYTHON` > 项目内 `.venv/bin/python` > `python3` > `python`。`.command` 已带可执行位（从压缩包解开后需 `chmod +x scripts/*.command`）。

功能：

- **新建任务**：格式转换（convert）、检查摘要（inspect）、JYPACK 解包（extract）。
- **直接选目标格式**：不再区分 OTIO 方向，输出格式下拉直接列出全部可写格式（otio / otioz / fcpxml / xmeml / prproj / drt / drp / dra / edl / aaf）；
  JYPACK 与剪映草稿文件夹是只读来源格式，不出现在目标格式里。选择输入文件后会立即识别格式（`/api/detect`）并自动给出提示，
  源与目标同格式、写 `.drp` 缺模板、EDL 无帧率等不兼容/注意事项会显示在目标格式下方。
- **目标格式选 `otioz` 时出现「剪映优化」勾选框**（默认勾选）：勾选后使用剪映支持的字段和格式（按剪映 OTIO 开放草稿协议裁剪，可直接导入剪映专业版）；
  不勾选则按 OTIOZ 官方公开标准匹配、转换、应转尽转（保留 `effects` / 转场 / 标记 / 元数据 / 原帧率，不注入剪映专属字段，对应 `--no-jianying`）。
- **XML 来源选择仅在输入为 XML 时显示**：输入 `.xml` / `.fcpxml` 才出现「XML 来源软件」（默认自动判断），
  判断完成后立即调用 `/api/preview` 显示解析预览（时间线名、fps、轨数、片段数、转场、将映射/丢弃的项）。
- **输入文件 / 剪映草稿文件夹**：提供「选择文件」与「选文件夹」两个原生按钮，剪映草稿文件夹
  （Windows 如 `D:\JianyingPro Drafts\12月21日`；macOS 如 `~/Movies/JianyingPro/User Data/Projects/<草稿名>`）可直接选择。
- **输出地址与文件名**：每次任务可单独指定输入文件、输出格式（或自动按扩展名）、输出目录、输出文件名；
  文件名留空时用 `输入文件名 + 新扩展名`；重名自动加 `_1`，勾选「允许覆盖」则覆盖。
- **XML 来源软件**：选好输入文件后自动调用 `/api/detect` 判断是哪个软件导出的（Premiere Pro / DaVinci Resolve / Final Cut Pro 7 / FCP X），
  在「XML 来源软件」提示行里显示识别结果、置信度、依据，以及将按该软件特性映射的内容（变速 / 转场等）；
  也可从下拉菜单手动指定（手动指定会覆盖自动判断并传给 CLI 的 `--xml-source`）。
- **深色 / 浅色主题**：右上角按钮切换，偏好保存在 localStorage；首次进入跟随系统 `prefers-color-scheme`；
  也可用 `?theme=light` / `?theme=dark` 直接指定。所有页面元素（卡片、日志、徽章、弹窗）都有浅色适配。
- **高级选项**：fps、时间线序号、FCPXML 版本（1.7–1.11）、EDL 丢帧/非丢帧、模板 DRP、媒体相对路径基准目录、
  封包素材（OTIOZ 的 `media/` · DRA 的 `MediaFiles/`，目标为 otioz / dra 时默认勾选）、JYPACK 解包不含媒体。
- **素材链接弹窗（OTIOZ / DRA 封包）**：目标为 otioz / dra 且勾选封包时，创建任务前自动检查时间线引用的素材：
  原路径存在 → 直接用；找不到 → 在输入目录与用户添加的搜索文件夹里按文件名/帧数/时长/帧率/编码器匹配；
  仍有缺失时弹出「素材链接」框，逐个素材可选候选（强匹配默认预选、弱匹配⚠ 需手动确认）、「手动选择文件…」、
  「添加搜索文件夹…」重新扫描；未链接的素材不进包。确认后 `mediaMap` / `relinkDirs` 随任务提交。
- **封包默认开启**：`.otioz` 把素材写入 `media/` 并改写 `target_url`；`.dra` 把素材写入 `MediaFiles/` 并把工程
  `MediaFilePath` 指向随包素材。取消勾选「封包素材」则只写时间线。
- **任务列表**：排队中 / 运行中 / 已完成 / 失败 / 已取消 / 已中断；实时日志、取消、重试、打开输出位置、删除记录、清理已结束。
  任务持久化到 `data-dir/tasks.json`（默认 `~/.timerliner_ui`），重启后保留。
- **服务控制**：右上角「重启服务」——拉起同端口新进程（新 PID）并退出旧进程，页面自动重连、任务列表保留；
  「关闭服务」——中止运行中任务并退出整个服务（页面显示离线提示；再次使用时双击 `scripts/start.command` / `scripts/start.bat` 即可一键重新启动并自动重连）。
- **来源包选项（JYPACK / 剪映草稿 / DRA）**：输入 `.jypack` / `.zip` / `.dra` / 剪映草稿文件夹且任务类型为转换时自动检查包内容并在表单显示：
  - 包内含素材 → 询问「是否输出素材文件」，勾选后输出到 XML 同目录的 `<时间线名>_clips/` 文件夹；
  - 包内含多条时间线 → 询问「全部导出」还是「只导出指定一条」（下拉选择）；
  - 素材只输出所选时间线实际引用到的文件（若选「全部导出」，每条时间线各自输出到自己的 `<时间线名>_clips/`）。
- **目录浏览**：所有「浏览」按钮调用系统原生文件 / 文件夹选择器（Windows 用 PowerShell WinForms 对话框，
  macOS 用 `osascript` 系统对话框，两者都兜底 tkinter；原生不可用时才退回网页内目录浏览）。Windows 下选择结果经 UTF-8
  临时文件回传，不依赖控制台代码页，中文路径和含空格的路径原样保留；任务里的「打开位置」在 Windows 用
  `explorer /select,"带空格的路径"`、macOS 用 `open -R <文件>` / `open <目录>`、Linux 用 `xdg-open`。

说明与注意：

- 任务由后台单 worker 串行执行子进程（`python -m timerliner ...`），关闭/重启服务会中断运行中的任务（标记「已中断」后可重试）。
- 本地工具，无鉴权，默认仅监听 `127.0.0.1`；请勿暴露到不可信网络。
- 常用 API：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | PID / 端口 / 运行时间 / 任务计数 |
| GET | `/api/formats` | 支持的格式与别名 |
| GET | `/api/tasks`、`/api/tasks/<id>` | 任务列表（不含日志）/ 任务详情（含日志） |
| POST | `/api/tasks` | 创建任务 `{kind, input, outputDir, outputName, toFormat, fromFormat, overwrite, options}` |
| POST | `/api/tasks/<id>/cancel`、`/retry`；DELETE `/api/tasks/<id>` | 取消 / 重试 / 删除记录 |
| POST | `/api/tasks/clear` | 清理已结束任务 |
| POST | `/api/service/restart`、`/api/service/shutdown` | 重启 / 关闭整个服务 |
| GET | `/api/browse?path=...` | 目录浏览（输入文件 / 输出目录选择器） |
| GET | `/api/detect?path=...` | 判断文件格式与来源软件（`{format, app, label, confidence, signals, xml_kind, version}`） |
| GET | `/api/preview?path=...` | 快速预览输入解析结果（时间线名、fps、轨数、片段数、转场、将映射/丢弃） |
| GET | `/api/jypack/inspect?path=...` | 检查 JYPACK / 剪映草稿文件夹：是否含素材、时间线列表（`{has_media, media_count, timelines, timeline_count}`） |
| GET | `/api/media/plan?path=...&timelines=all&relinkDir=...` | 素材计划：每个素材是否已找到 / 按文件名重链 / 候选（含帧数、帧率、编码、评分与依据）；`relinkDir` 可重复 |
| POST | `/api/pick` | 调用系统原生文件/文件夹选择器（`{mode: "file"\|"dir", start, title}` → `{path, cancelled, fallback}`） |
| POST | `/api/reveal` | 在系统文件管理器中打开输出位置 |

## 双端兼容（Windows / macOS）

读写端拿到的媒体引用可能是 POSIX 绝对路径、Windows 盘符路径、UNC、`file://` URL 或包内相对路径，
不能直接用本机 `pathlib` 解释（macOS 上反斜杠只是普通字符、盘符不是绝对路径；Windows 上 POSIX 绝对路径会被当成当前盘根）。
统一走 `src/timerliner/pathspec.py`：

- `basename()`：`/` 与 `\` 都当分隔符，URL 先取 path 并解 `%XX`（两端取到的文件名一致）。
- `local_path()`：`file://localhost/D:/x.mp4` 的前导斜杠**两端都**去掉（macOS 上不再变成根目录下的 `/D:`）；
  POSIX 上把 `media\a.mp4` 归一成 `media/a.mp4`；`file://server/share/x` 还原成 UNC。
- `to_file_url()`：本机存在的路径保持旧行为（`resolve().as_uri()`）；其它平台的绝对路径按**原产平台**转 URI
  （`D:\dir\a b.mp4` → `file:///D:/dir/a%20b.mp4`，`/Users/me/a.mp4` → `file:///Users/me/a.mp4`），
  不再出现「macOS 上把 Windows 路径拼到 cwd 生成垃圾 URI」「Windows 上把 POSIX 路径当相对路径」；
  相对路径原样保留（不猜 base，向后兼容）。
- `sanitize_filename()` / `safe_rel_parts()` / `safe_join()`：落盘文件名与包内路径在两端都合法
  （去 Windows 非法字符、避开保留设备名、限长），并保证包内条目（盘符 / `..`）不会跳出输出目录。

其它双端行为：

- **原生选择器**：Windows PowerShell WinForms → macOS `osascript` → 兜底 tkinter → 兜底网页目录浏览。
- **打开位置**：Windows `explorer /select,`、macOS `open -R`（文件）/ `open`（目录）、Linux `xdg-open`。
- **服务控制**：后台拉起用 `DETACHED_PROCESS`（Windows）/ `start_new_session`（POSIX）；停止时 Windows `taskkill /T`，
  POSIX 对进程组发 SIGTERM→SIGKILL（等价「结束进程树」）。
- **EDL** 统一写 CRLF（CMX3600 规范，Windows 行为不变）；其余 XML / OTIO 仍按平台换行（内容等价，双端都能读）。
- **文件名**：Web 任务输出名仍按 Windows 口径校验（拒绝 `/ \ : * ? " < > |`），保证 macOS 上产出的文件拿到 Windows 也能用。
- **退出码**：`python -m timerliner ui --status/--stop/--detach` 的退出码现在会透传（原先恒为 0），脚本才能判断成败。
- **启动脚本**：解释器优先级 `TIMERLINER_PYTHON` > 项目内 `.venv/bin/python` > `python3` > `python`；
  启动前依据 `config/requirements.txt` 检查全部运行时依赖，缺失时自动创建/修复项目内 `.venv` 并安装依赖，不再抛 traceback。
  macOS 脚本里的 bash 变量一律写成 `${var}`——中文 UTF-8 locale 下 `$var` 后紧跟全角字符（如 `）`）会被当成变量名的一部分而报 `unbound variable`。

### 尚未在真机上验证的部分

- macOS 原生文件选择器（`osascript`）与「打开位置」（`open -R`）只有单元测试覆盖（脚本生成 / 取消 / 失败回退、参数形态），
  **没有在真实图形会话里点击验证过**；AppleScript 语法用 `osacompile` 编译通过。
- 路径 / URL 改动在**真实 DRP / DRA / 剪映草稿样本**上没跑过（这些样本只存在于原 Windows 机器，对应测试在本机全部跳过）。
- Windows 端本轮未实测：`scripts/start.bat` / `scripts/stop.bat` / `scripts/status.bat` 与 PowerShell 选择器保持原样，改动集中在跨平台路径层与 macOS 分支。

## 时间码测试视频（外部资源，不在本仓库）

> 以下素材与脚本位于原 Windows 机器的 `D:\PDEVs\otiotest`，**不在本仓库内**；相关测试（`tests/test_media_resolve.py`）
> 在缺少该目录时自动跳过。换机器验证需要自行准备同规格素材，或改测试里的路径。

已生成 11 个 **3 分 01.5 秒** 黑底烧录时间码视频，覆盖 23.976 / 24 / 25 / 29.97 NDF / 29.97 DF / 30 / 48 / 50 / 59.94 NDF / 59.94 DF / 60。
时间码下方有一条 **指示色带**：每秒换色，每分钟第 1 秒（秒位 0）为**黄**，第 2 秒起**红 / 绿交替**（第 2 秒红、第 3 秒绿…），
规则 `pos = floor(t) % 60; pos==0 黄; 奇数 红; 偶数(>0) 绿`，写在 `manifest.json` 的 `band` 字段。

全部通过验证（11/11 视频，100 个抽样帧）：容器/帧数/时长/流 timecode/完整解码/画面/烧录时间码比对（IoU 最低 0.985、相邻帧最高 0.937）/
**色带颜色 100/100**，`timerliner.timecode` 的 30 项 SMPTE 检查也全部通过。
详见 `D:\PDEVs\otiotest\README.md` 与 `verify_report.json`；重新生成/验证脚本为
`generate_timecode_videos.py`（`--force` 全部重生成）、`verify_timecode_videos.py`（需 `PYTHONPATH` 指向本仓库）。

## 格式说明与边界

### OTIO / OTIOZ（官方标准 / 剪映优化）

- `.otioz`：按 OpenTimelineIO 官方公开标准打包，ZIP 根目录含 `version.txt`（`1.0.0`）与 `content.otio`，媒体放 `media/`
  且 `target_url` 用包内相对路径（POSIX `/`）；剪映模式下可带 `extra/aigc_info.json`、`extra/account.json`。
- **两种写出模式**（UI 目标格式选 `otioz` 时由「剪映优化」勾选框控制，CLI 对应 `--no-jianying`）：
  - **剪映优化（默认勾选）**：使用剪映支持的字段和格式，按剪映专业版 OTIO 开放草稿协议裁剪 / 收敛，保证导入剪映可用；
  - **标准 OTIOZ（不勾选）**：按 OTIOZ 官方公开标准匹配、转换、应转尽转——完整保留 OpenTimelineIO 的标准表达
    （`effects`、`Transition`、`Marker`、`global_start_time`、`metadata`、媒体 `available_range` 与各素材原帧率），
    不写入 `metadata.jianying` 或任何剪映兼容记录；显式指定 fps 时只重算轨道时间，媒体自身帧率不动。
- 读取兼容手册示例的 `Clip.1` + `media_reference`、`MissingReference.1` 文字素材。

以下剪映专属裁剪规则**仅在勾选「剪映优化」时生效**（不勾选时均不执行）：

- 写 `.otioz` 时自动补全剪映要求的最小字段：`Timeline.metadata.jianying.canvas`、每个素材的
  `metadata.jianying.material_id`；OTIO 0.18 输出 `Clip.2`（协议支持 Clip.1/Clip.2）。
- 写 `.otioz` 时移除 OTIO 0.18 序列化出的 `color` 字段（剪映协议 V1.0.0 无此字段，导入会报「不支持color」），
  并移除 `effects` 字段（剪映对标准 OTIO `effects` 整字段拒绝，报「不支持effects」）。**固定变速**转写到协议字段
  `Clip.metadata.jianying.speed`（0.1～100）；协议 4.4 要求 `source_range.duration` 是变速前源长度，所以写时
  duration × speed（播放时长 = 源长度 ÷ speed，时间线实际时长不变），读 `.otioz` 时 duration ÷ speed 并补回
  `LinearTimeWarp`。FreezeFrame / 曲线变速丢弃。丢弃项记到 `metadata.otio_bridge.otioz_dropped_effects`，转换记到 `otioz_mapped_speed`。
  空 `markers` 数组、ExternalReference 空字段也会去掉。
- **时间线帧率**：剪映 OTIOZ 协议没有独立帧率字段，草稿帧率由 `RationalTime.rate` 推断。写 `.otioz` 时把
  payload 里所有 `RationalTime`（片段 / 空隙 / 标记 / 源偏移 / 转场偏移）统一换算到**时间线帧率**（保持秒数，
  `value = round(秒数 × 帧率)`；正时长保底 1 帧），避免混合帧率时间线被剪映按第一条时间值推断错帧率。
  时间线帧率取 `metadata.otio_bridge.rate`；显式 `--fps`（UI 高级选项 fps）可覆盖并重新换算。对 XML / FCPXML /
  PRPROJ / DRT / DRP / DRA / AAF 等自带帧率的输入，`--fps` 不覆盖读取帧率（按源帧率读出并保持秒数），只在写
  OTIOZ 时作为目标时间线帧率；EDL 等无帧率来源仍用它读取。换算结果写入 `metadata.otio_bridge.otioz_timeline_rate`
  （`fps` / `source` = timeline|fps / `rescaled_times`）。
- 写 `.otioz` 时按协议收敛字段取值：`canvas.ratio` 只取协议枚举（非枚举且有宽高时省略）、`metadata.jianying.version`
  必须 `a.b.c`、`material_id` 必须 UUID、`speed` 在 0.1～100；Stack / Track 非空 `markers` 丢弃并记入
  `otioz_dropped_markers`；Clip 的 `markers` 规范为 `Marker.2` + 协议颜色枚举。
- 写 `.otioz` 时还会：剔除时长为 0 的 Clip / Gap（剪映报「时间参数无效，请检查起点、时长和帧率」，记入
  `otioz_dropped_zero_duration`）、去掉没有任何子项的空轨道（`otioz_dropped_empty_tracks`），
  并把 RationalTime 里恰好为整数的 `value` / `rate` 写成整数（例如 `24`、`368`）。
  普通 `.otio` 保持标准 OTIO 输出不受影响。剪映只接受包内相对路径或 HTTPS 的素材，所以默认把能找回的原始素材
  复制进 `media/` 并把 `target_url` 改写为 `media/<文件名>`（`--no-copy-media` 可关闭）。
- **转场**：剪映专业版 12.1.0 实测，未带剪映原生 `metadata.jianying` 的 `Transition.1`（含标准 `SMPTE_Dissolve`）
  导入会报「草稿数据校验失败，请检查字段和格式」，即使转场位置、对称偏移都合法。协议 5.9 要求
  `metadata.jianying.resource`（`resource_id` / `effect_id` 非空）必填，且转场只能位于同轨相邻两个启用的普通图片 / 视频
  片段之间，`in_offset == out_offset > 0`，`in+out ≤ 任一邻片段实际播放时长的一半`（按 speed 折算）。因此写 `.otioz`
  时丢弃来自 xmeml / FCPXML / EDL 的转场（记入 `metadata.otio_bridge.otioz_dropped_transitions`），时间线时长不变；
  只有带合法 `metadata.jianying.resource` 的剪映原生转场才保留。
- 同一 `target_url` 的多个 Clip 复用同一个 `metadata.jianying.material_id`；ZIP 根目录写 `version.txt`（`1.0.0`，可选，不控制导入版本）。
- 协议整理见 [`docs/jianying-otioz-protocol.md`](docs/jianying-otioz-protocol.md)；完整字段规范（2026-12-24 抓取全文）见
  [`docs/jianying-otio-v1.0.0-full.md`](docs/jianying-otio-v1.0.0-full.md)。

### 素材重链与封包（OTIOZ / DRA）

目标为 `.otioz`（剪映交换包）或 `.dra`（Resolve 项目存档）时，默认把时间线用到的素材一并封包：

1. **先看原路径**：时间线里 `target_url` 指向的文件存在 → 直接使用；相对路径按 `--base-dir`、输入文件所在目录、输入同级 `MediaFiles/` 解析。
2. **再按文件名找**：在输入目录及 `--relink-dir`（可多个）里递归扫描视频/音频/图片文件，同名的直接重链。
3. **文件名对不上时按内容匹配**：对候选文件用 ffprobe 取 总帧数 / 时长 / 帧率 / 编码器 / 分辨率 / 时间码，
   与时间线里片段的 使用帧数、源帧率、素材完整时长（xmeml `file/duration`、FCPXML asset duration）、编码等综合打分，
   给出「强匹配 / 弱匹配」候选与依据。
4. **Web UI 弹出「素材链接」框**：列出所有找不到的素材，每个可 从候选下拉里选（强匹配默认预选、弱匹配必须手动确认）、
   「手动选择文件…」、或「添加搜索文件夹…」重新扫描；未链接的素材不进包。确认后把 `mediaMap` 与 `relinkDirs` 随任务提交。
5. CLI 等价参数：`--relink-dir`、`--media-map`、`--relink-weak`（允许按内容自动重链）、`--no-copy-media`。
6. 封包结果：`.otioz` 写 `media/<文件名>` 并改写 `target_url`；`.dra` 写 `MediaFiles/<文件名>` 并把工程里的
   `MediaFilePath` 指向随包素材。只有被时间线引用的素材才会进包，重复文件名自动加后缀。

### FCPXML

- 读：`resources`（format/asset/media-rep）、`project/sequence`、`spine`、`asset-clip`/`ref-clip`/`clip`/`title`/`gap`/
  `video`/`audio`、连接片段（`lane`，正数视频 / 负数音频）、序列与片段 `marker`、常量变速 `<timeMap>`。
- 写：主故事线（第一条视频轨）→ spine 连续 `asset-clip`/`gap`；其余视频轨 → 连接片段 `lane=1..N`；
  音频轨 → 连接片段 `lane=-1..-N`；`offset` 按父片段源时间换算（符合 FCPXML 规则）。
- 变速：`<timeMap>` 的常量斜率 ↔ OTIO `LinearTimeWarp` / `FreezeFrame`（写为两个 `timept`）；
  多 `timept` 的变速曲线读入时丢弃，记入 `metadata.otio_bridge.fcpxml_import`。
- 默认写 1.7，可 `--fcpxml-version 1.9` 等。`.fcpxmld` 目录读取 `Info.fcpxml`。
- 不保留滤镜、转场、特效参数、复合片段内部结构（转场/嵌套会被丢弃或降级为普通片段）。

### XML（xmeml：Premiere / DaVinci / FCP7）

- **来源软件自动识别**（`detect` / `/api/detect` / 转换后 `timeline.metadata.source_app`）：
  - `<fcpxml>` → **Final Cut Pro X**（high）
  - `<xmeml>` 中出现 Premiere 专有特征 → **Adobe Premiere Pro**（`pproTicks/pproTicksIn/pproTicksOut`、`linkclipref`、文本 "Premiere Pro"，high/medium）
  - 出现 "DaVinci Resolve" / "Blackmagic Design" → **DaVinci Resolve**（high）；仅有 `xmeml version="5"` → Resolve（low）
  - 仅有 `xmeml version="4"` 且无厂商特征 → **Final Cut Pro 7**（low，仅提示）；无任何特征 → `unknown`（low）
  - `drt/drp` → DaVinci Resolve（high）；`otioz/jypack` → 剪映（high）；`aaf` → Avid（medium，AAF 为通用容器）
  - 结果为启发式判断，返回 `signals` 依据、`confidence` 与 `optimizations`（按该软件特性将映射的内容）；
    用户可用 `--xml-source` / UI 下拉菜单强制指定来源（`premiere|resolve|fcp7|fcpx`）。
    指定为具体软件会直接决定解析器（如当作 FCP X 就用 FCPXML 解析器、当作前述三者就用 xmeml 解析器），并写入 `source_app.selected/confidence="user"`。
- **按来源软件优化解析（识别不只是标注）**：能对应到 OTIO 的内容会映射，对应不上的丢弃：
  - 变速：Premiere `Time Remap`、FCP7 `Timeremap`、Resolve `Speed` 滤镜的 `speed` 参数（百分比，100=1x，`reverse` 参数）
    → OTIO `LinearTimeWarp(time_scalar)`，`speed=0` → `FreezeFrame`；没有显式滤镜时可用 `in/out` 与 `start/end` 比例推断（Premiere 导出常如此）。
    变速曲线（多关键帧）无法对应常量变速 → 丢弃。
  - 转场：`<transitionitem>`（Cross Dissolve 等）→ `otio.schema.Transition`（叠化为 SMPTE_Dissolve，其余 Custom）；
    落在相邻片段切点上的才映射，片头/片尾或无法定位的转场丢弃。
  - Premiere 专有：`pproTicksIn/Out` 存在时作为精确源入出点；`<link>` 链接组保存在 `clip.metadata.xmeml.links`，
    写回 Premiere 风格时按新旧 clipitem id 重新映射。
  - 其它滤镜（Lumetri Color、基础运动、不透明度等）OTIO 无对应结构 → 丢弃。
  - 导入报告：`timeline.metadata.otio_bridge.xmeml_import` 记录 `app`、`mapped`（speed/freeze/transitions/ppro_ticks/links 次数）、
    `dropped`（类型、名称、原因，最多 50 条）与 `dropped_count`；`inspect` 输出里也会带出。
- **写出风格跟随来源软件**：Premiere → `version="4"` + `Time Remap` 滤镜 + `pproTicksIn/Out` + `<link>`；
  FCP7 → `version="4"` + `Timeremap`；Resolve → `version="5"` + `Timeremap` + 序列 `<comment>`。
  手指定 `--xml-source` 时也决定输出风格。
- `.xml` 自动识别：根元素 `<fcpxml>` → FCPXML；`<xmeml>` / `<sequence>` → xmeml。
- 读：序列名称、帧率（`timebase` + `ntsc`）、分辨率、video/audio 轨、`clipitem`（start/end/in/out、
  `file/pathurl`）、`transitionitem`、`filter`（变速）、`marker`。
- 写：含 `sequence`/`rate`/`media`（video 格式、视频与音频轨）、`clipitem`、变速滤镜、`transitionitem`、`file`、`marker`。
- **Resolve 导出 XML 的 `start=-1` / `end=-1`**：Resolve 导出时，头/尾带转场的片段会把 start 或 end 写成 `-1`（真实边界在相邻
  `transitionitem` 的切点上）。读取时按文档顺序回推：起点向前找锚点（转场切点 / 上一片段结束），终点向后找锚点
  （转场切点 / 下一片段起点 / 序列时长），得到正确的片段位置与时长，不再产生 0 时长片段。
  Resolve 的 `Time Remap` 会带 `variablespeed=1` + `graphdict` 曲线参数，按变速曲线处理（丢弃并记入报告），
  不会再把 `variablespeed` 的 1 误读成速度值（以前会得到 0.01 的假变速）。
- 嵌套序列、调色/运动类滤镜、变速曲线不保留（丢弃并记入报告）。

### DRT / DRP（DaVinci Resolve）

- 已用真实 Resolve 19.1 导出的 `.drp` 核对：ZIP 内 `SeqContainer/<uuid>.xml` 含
  `VideoTrackVec`/`AudioTrackVec`/`SubtitleTrackVec` → `Sm2TiTrack` → `Items` →
  `Sm2TiVideoClip`/`Sm2TiAudioClip`（`Name`/`Start`/`Duration`/`MediaStartTime`/`MediaFilePath`/
  `MediaFrameRate`）；`MediaPool/**/MpFolder.xml` 的 `Sm2Timeline/Name` 为时间线名。
- 读：解析所有轨道、gap、片段源偏移、媒体路径、帧率（来自 `MediaFrameRate` 小端 double 十六进制）、时间线名。
- 写 `.drt`：生成同结构的 `SeqContainer/*.xml` + `MediaPool` 时间线索引（实验性，能否被 Resolve
  导入取决于 Resolve 版本对最小 FieldsBlob 的容忍度）。
- 写 `.drp`：**必须** `--template-drp`（或 Python `Options(template=...)`），在模板 ZIP 中替换
  `SeqContainer`；没有模板无法构造 `project.xml` 等 Resolve 专有数据，会明确报错。
- **`.dra` 项目存档**：目录里是 `project.drp`（或任意 `.drp`）+ `MediaFiles/`（媒体和/或代理）。
  读取时用内层 `project.drp`，并把工程里指向已不存在路径的媒体**按文件名重链到 `MediaFiles/`**；
  `--extract-media` / UI 中「输出素材」把所选时间线用到的媒体复制到输出目录的 `<时间线名>_clips/`；
  写出 `.dra` 同样需要 `--template-drp`，生成 `<名字>.dra/project.drp`，勾选 `--copy-media` 时把引用到的本地媒体复制进 `MediaFiles/`。
  多时间线选择、来源识别（Resolve）与 `.drp` 一致。

### EDL（CMX3600）

- 支持 `TITLE`、`FCM`、事件行（`001  REEL V C src_in src_out rec_in rec_out`）、`* FROM CLIP NAME:`、
  音频通道（`A` / `A2` …）、`AA` 双声道、`AA/V`。
- EDL 无帧率信息：读取用 `--fps`（默认 25）；`.edr` 同 EDL 解析。
- CMX3600 只有单层视频通道：多视频轨写入 EDL 会合并到 `V`，读回后不保留分层。

### AAF（pyaaf2）

- 基础 Composition：视频/音频轨、SourceClip/Filler、MasterMob/SourceMob、`NetworkLocator` 媒体路径。
- 支持读写；不处理特效、转场、关键帧、复杂描述符与内嵌媒资。
- 读取非本源 AAF 时对 `CompositionMob` 做通用遍历（slot.media_kind、Sequence.components）。

### JYPACK / 剪映草稿

- 解码 JY/ZIP 容器（`JY\x03\x04` 等签名还原为 ZIP），校验 CRC 与路径安全。
- 读取 `draft_content.json` / `draft_info.json`（或目录），解析 `tracks[].segments[]`、
  `materials.{videos,audios,texts}`、`target_timerange`/`source_timerange`（微秒）、`canvas_config`。
- **多时间线**：容器内每个 `draft_content.json` / `draft_info.json` 视为一条时间线；`list_timelines` 可列出，
  `load_draft(path, index)` 选择第 N 条；`jypack xml` / `convert` 支持 `--timeline` / `--jypack-timeline 0|1|all`。
  全部导出时输出文件名为 `<原名>_<时间线名>.<ext>`。
- **素材输出**：`--extract-media` 把所选时间线用到的素材解到输出同目录的 `<时间线名>_clips/`（只含该时间线引用到的文件）；
  Web 控制台在输入 JYPACK 时自动询问是否输出素材、是否全部时间线还是指定一条。
- `extract` 解出媒体/JSON/包内 XML；`xml` 子命令把草稿转成 FCPXML / xmeml / OTIO。
- 剪映 6.0+ 加密的 `draft_content.json` 会被识别；**现已内置离线解密**（AES-256-GCM，密钥/IV 夹带在密文 base64 文本的 12 个固定偏移里，
  不依赖剪映客户端与 `videoeditor.dll`，需 `cryptography` 库）。实测可解开剪映专业版 12.1 的 `draft_content.json` / `draft_meta_info.json`。

### 剪映工程草稿文件夹（JianyingPro Drafts）

- 识别：文件夹含 `draft_content.json` 或 `Timelines/project.json` 即判为 `draft`（只读来源格式）。
- 多时间线草稿（剪映 11+/12+）：`Timelines/project.json` 给出时间线清单（`main_timeline_id`、`timelines[].id/name`），
  每条内容在 `Timelines/<id>/draft_content.json`（加密，可离线解密）；每条时间线单独可选。
- 单时间线草稿：根目录 `draft_content.json`（名称取 `draft_meta_info.json` 的 `draft_name` 或文件夹名）。
- 输出逻辑与 JYPACK 一致：多时间线询问「全部导出 / 指定一条」；有素材则询问是否输出到 `<时间线名>_clips/`
  （草稿文件夹的素材 = 文件夹内 `Resources/` 等自带的媒体文件 + 位于草稿目录内被引用的媒体）。
- 转换对象：所有可写格式（OTIO / OTIOZ / FCPXML / XML / PRPROJ / DRT / DRP / EDL / AAF）。

### PRPROJ（Adobe Premiere Pro 工程）

- 格式：UTF-8 XML（`<PremiereData Version="3">`），常见为 gzip 压缩；不是树形嵌套而是**扁平对象图**，
  Sequence / TrackGroup / ClipTrack / TrackItem / SubClip / MasterClip / Clip / MediaSource / Media 通过
  `ObjectID/ObjectUID` 与 `ObjectRef/ObjectURef` 互相引用；时间单位是 ticks（254016000000 ticks = 1 秒）。
- 读：按上述引用链还原视频/音频轨道、片段（Start/End）、源入出点（InPoint/OutPoint）、变速（`PlaybackSpeed` → `LinearTimeWarp`）、
  转场（`VideoTransitionTrackItem` → `Transition`）、媒体路径（`Media/FilePath`），多序列按 `--timeline-index` 选择。
- 写：生成同结构的 gzip XML（OS 字节按 Adobe 惯例设为 19），写出后能被通用的 `.prproj` 解析器（prproj-parser）正常识别。
  **注意**：写出为实验性实现，尚未在真实 Premiere Pro 中验证打开效果（建议先用真实工程做模板对比 / 验证）。
- 读入后 `metadata.otio_bridge.prproj_import` 记录映射与丢弃计数。

## 测试

```bash
pip install -r config/requirements-dev.txt      # pytest + requests（运行时依赖见 config/requirements.txt）
python -m pytest tests -q                # 或 .venv/bin/python -m pytest tests -q
```

macOS（Python 3.12）实测 **132 通过 / 14 跳过**；Windows 上平台相关用例不同，条数会有差异。

跳过的 14 条分两类：

- **平台相关**（另一平台上必然跳过）：Windows PowerShell 选择器 3 条（`test_unicode_paths.py`）、Windows 盘符 file URL 1 条（`test_resolve_negative_time.py`）。
- **缺少真实样本**（两端都跳过）：真实 DRP / DRA 7 条（`test_dra.py` 6、`test_media_resolve.py` 1）、剪映「12月21日」草稿 2 条（`test_draft_prproj.py`）、时间码测试素材 1 条（`test_media_resolve.py`）。
  样本路径硬编码在测试里（`C:\Users\caojiayang\Downloads\…`、`D:\PDEVs\otiotest`、`D:\jydraft\JianyingPro Drafts\12月21日`），换机器要改。

覆盖：时间码（含 29.97 / 59.94 丢帧与 EDL 丢帧往返）、FCPXML 1.7/1.9 往返、xmeml 往返、EDL 往返、DRT 往返、
OTIOZ 往返（含剪映最小示例与 `--copy-media`）、AAF 往返、JYPACK 解码/检查/提取/转 XML、加密草稿检测；
XML 来源识别（Premiere / Resolve / 通用 v4 / FCPXML）、`--xml-source` 手动覆盖与 metadata；
来源特性映射：Premiere Time Remap 变速 + pproTicks + 链接组、FCP7 Timeremap 变速/倒放/冻结帧 + 叠化转场、
Resolve Speed + 注释、`in/out` 比例推断变速、变速曲线丢弃并记入报告、FCPXML `timeMap` 变速往返与曲线丢弃；
剪映工程草稿文件夹（加密草稿离线解密、多时间线、`Resources` 素材到 `<时间线名>_clips`）、PRPROJ 读写往返（变速/转场/多轨）；
Web UI：`build_task_spec` 输出路径/文件名规则、任务创建与执行（convert / inspect）、同名自动加 `_1`、参数错误 400、
XML 来源识别接口、`/api/detect`、xmlSource 透传 `--xml-source`、
重启服务（新 PID，同一端口，任务保留）、关闭服务（端口不可用）。

双端兼容（`tests/test_cross_platform.py`）：pathspec 的形态判断 / `basename` / `local_path` / `to_file_url`、
写出端 file URI 与文件名（FCPXML / AAF / xmeml / prproj）、OTIOZ 封包（POSIX file URL、条目名清洗）、
包内路径落盘安全（盘符 / `..` / UNC / GBK 条目名）、macOS `osascript` 选择器与「打开位置」、EDL CRLF、CLI 退出码透传。
平台相关用例按平台跳过（Windows PowerShell 选择器、真实 DRP/DRA/剪映样本、时间码素材），所以两端实际执行条数不同。

## 目录结构

```
Timerliner/
├── README.md                 # 项目说明
├── pyproject.toml            # 打包与 pytest 配置（src layout）
├── launcher.py               # 统一启动器：依赖检查 + 自动修复 + 启动程序
├── config/
│   ├── requirements.txt      # 运行时依赖（依赖检查的唯一来源）
│   └── requirements-dev.txt  # 测试依赖（pytest + requests）
├── scripts/
│   ├── start.bat / start.command   # 启动 UI（自动检查/修复依赖 + 后台启动 + 打开浏览器）
│   ├── stop.bat / stop.command     # 停止 UI（优雅关闭，超时按 ui.pid 结束进程树）
│   └── status.bat / status.command # 查看 UI 运行状态
├── src/timerliner/
│   ├── __main__.py          # python -m timerliner（内置依赖检查与自动修复）
│   ├── bootstrap.py         # 依赖检查、.venv 自动创建与安装（仅标准库）
│   ├── cli.py               # 命令行
│   ├── timecode.py          # 帧/秒/时间码/FCPXML RationalTime
│   ├── otio_utils.py        # OTIO 构造与读取辅助
│   ├── media_resolve.py     # 素材解析 / 重链 / 封包（OTIOZ · DRA）
│   ├── pathspec.py          # 平台无关的路径 / URL 规范化（双端兼容层）
│   ├── formats/
│   │   ├── __init__.py      # 注册表、自动识别、读写入口（含 xml_source 解析器选择）
│   │   ├── base.py          # Options / FormatHandler
│   │   ├── detect.py        # 来源软件识别（Premiere / Resolve / FCP7 / FCP X…，带证据与置信度）
│   │   ├── timelines.py     # 多时间线枚举与选择
│   │   ├── otio_json.py     # .otio / .otioz
│   │   ├── fcpxml.py        # FCPXML 1.7–1.11
│   │   ├── xmeml.py         # FCP7 / Premiere / DaVinci XML
│   │   ├── prproj.py        # Premiere Pro .prproj（扁平对象图 XML，gzip）
│   │   ├── resolve.py       # .drt / .drp / .dra
│   │   ├── edl.py           # CMX3600 EDL / EDR
│   │   ├── aaf.py           # AAF (pyaaf2)
│   │   ├── jianying.py      # .jypack / 剪映草稿文件夹 / draft_content.json（含加密草稿离线解密）
│   │   └── passthrough.py   # 透传辅助
│   └── web/
│       ├── server.py        # 本地 HTTP 服务：任务队列、重启/关闭、目录浏览、/api/detect、后台启动/停止
│       ├── __main__.py      # python -m timerliner.web
│       └── static/
│           ├── logo.svg     # Timerliner 图标（时间线 + 计时播放头）
│           ├── index.html   # 控制台页面（含主题切换、XML 来源软件下拉与识别提示）
│           ├── app.js       # 前端交互（无依赖）
│           └── style.css    # 深色 / 浅色主题变量
├── docs/
│   ├── FEATURES.md                 # 完整功能清单
│   ├── jianying-otioz-protocol.md  # 剪映 OTIOZ 协议整理
│   └── jianying-otio-v1.0.0-full.md # 协议完整字段规范（抓取全文）
├── tools/
│   └── ref_inspect.py       # 开发辅助：对比不同软件导出的同一工程（不进包、不被测试引用）
├── tests/
│   ├── conftest.py          # 将 src/ 加入 sys.path 与 PYTHONPATH
│   ├── fixtures/sample_timeline.fcpxml  # 测试夹具
│   ├── sample.py            # 构造示例时间线
│   └── test_*.py            # 各模块测试
└── .venv/                   # 可选：项目内虚拟环境（启动器自动创建/发现；不属于源码）
```

## 已知限制

- 所有格式互转都是**剪辑结构级别**（轨道、片段、源入出点、位置、基础标记、媒体引用）；
  调色、特效参数、转场曲线、速度曲线、关键帧动画不跨格式保留。
- 时间码帧率对齐以时间线帧率为准；非整帧时长四舍五入到帧。
- 写 `.drp` 需模板；`.drt` 为尽力而为格式（Resolve 私有字段未全量重建）。
- FCPXML 未做 Apple DTD 联机校验（环境中无 DTD）；只使用 1.7–1.11 共有基础元素。
- **跨平台路径无法凭空互转**：macOS 上读到的 Windows 绝对路径（`D:\...`）只能按文件名重链，无法直接访问；
  写出的 `.prproj` / `.dra` 里媒体路径是原样值，跨平台打开仍需重链（`--relink-dir` / 素材链接弹窗）。
- xmeml 的 `<pathurl>` 仍原样写出来源值（不做 file URL 化），保持向后兼容；跨平台导入时由目标软件自行解析或重链。
- XML / OTIO / OTIOZ 的换行仍随平台（Windows CRLF、macOS LF）；内容等价、双端都能读，只有字节级差异。EDL 例外（统一 CRLF）。
- 素材按内容匹配依赖 `ffprobe`（macOS：`brew install ffmpeg`）；没有 ffprobe 时只能按文件名重链。
- 真实样本与真机交互未验证的部分见[双端兼容 · 尚未在真机上验证的部分](#尚未在真机上验证的部分)。

## 故障排查

| 现象 | 原因 / 处理 |
|---|---|
| 启动报依赖缺失 / pip 安装失败 | 启动器会自动创建 `.venv` 并安装 `config/requirements.txt`；若网络或 pip 源不可用，可手动执行 `python launcher.py --fix` 查看详细错误，或用 `TIMERLINER_PYTHON=/path/to/python3 ./scripts/start.command` 指定基础解释器 |
| 终端里能跑、双击不行 | 双击时 PATH 与终端不同。脚本优先用项目内 `.venv`，其次才找 `python3` |
| 双击后窗口一闪而过 | 正常：未设 `TIMERLINER_NO_PAUSE=1` 时脚本会等回车；启动失败看日志 `~/.timerliner_ui/ui-server.log` |
| `.command` 提示没有权限 / 无法执行 | `chmod +x scripts/*.command`（从压缩包解开后执行位会丢） |
| 页面报「无法打开系统文件选择器」 | 会自动退回网页内目录浏览。macOS 需要在有图形会话的终端里启动服务；`osascript` 不可用时还会试 tkinter |
| 端口被占用 | 服务会等旧进程释放端口最多 15 秒；仍失败换端口：`./scripts/start.command --port 8791` |
| `ui --status` 返回非 0 | 这是预期：未运行时返回 1（退出码现在会透传，脚本靠它判断成败） |
| 素材只按文件名匹配、候选没有帧数/编码 | 没装 `ffprobe`（macOS：`brew install ffmpeg`） |
| 输出文件名被拒 | 文件名不能含 `/ \ : * ? " < > \|`（按 Windows 口径校验，保证跨平台可用）；目录请填在「输出地址」 |
| 写 `.drp` / `.dra` 报错 | 必须提供 `--template-drp`（真实 Resolve 工程导出文件），Resolve 专有数据无法凭空构造 |
| 转换后媒体离线 | 时间线里的绝对路径在本机不存在。用 `--relink-dir` 或 UI 的「素材链接」弹窗按文件名 / 内容重链 |
| 改了 `.command` 脚本后报 `unbound variable` | 中文 locale 下 bash 会把 `$var` 后面紧跟的全角字符当成变量名的一部分，变量一律写成 `${var}` |
