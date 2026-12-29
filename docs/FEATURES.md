# Timerliner 功能清单

> 以 OpenTimelineIO（OTIO）为中枢的时间线格式互转工具：命令行 + 本地 Web 控制台。

## 一、格式互转

| 编号 | 格式 | 方向 | 说明 |
|---|---|---|---|
| 1 | **FCPXML 1.7–1.11**（Final Cut Pro X） | 读 / 写 | 默认写 1.7，可指定版本；支持 `spine`、连接片段 `lane`、`timeMap` 常量变速、标记、gap |
| 2 | **DRT / DRP**（DaVinci Resolve） | 读 / 写 | 解析 `SeqContainer` / `MediaPool`；写 `.drt` 为实验性；写 `.drp` 需 `--template-drp` 真实模板 |
| 2b | **DRA**（DaVinci Resolve 项目存档） | 读 / 写 | 目录形式：`project.drp` + `MediaFiles/`（媒体 / 代理）。读取时工程里的失效路径按文件名自动重链到 `MediaFiles`；可把所选时间线用到的素材导出到 `<时间线名>_clips/`；写出需 `--template-drp`（目录内含 `project.drp`，勾选「复制媒体」时把引用到的本地媒体复制进 `MediaFiles/`） |
| 3 | **XML（xmeml）**：Premiere XML / DaVinci XML / FCP7 XML | 读 / 写 | `.xml` 自动区分 `<fcpxml>` 与 `<xmeml>`；写出风格跟随来源软件 |
| 4 | **PRPROJ**（Premiere Pro 工程） | 读 / 写 | 读扁平对象图（gzip XML）；写为实验性（未在真实 PR 中验证打开效果） |
| 5 | **EDL（CMX3600）/ EDR** | 读 / 写 | 支持 `TITLE`/`FCM`/事件行/`* FROM CLIP NAME:`/音频通道/`AA`；`.edr` 按 EDL 处理；读取用 `--fps` |
| 6 | **AAF**（pyaaf2，基础 Composition） | 读 / 写 | 视频/音频轨、SourceClip/Filler、MasterMob/SourceMob、`NetworkLocator` |
| 7 | **OTIO / OTIOZ** | 读 / 写 | 目标格式选 `otioz` 时出现「剪映优化」勾选框（默认勾选；CLI 对应 `--no-jianying`）：**勾选**使用剪映支持的字段和格式，自动补剪映协议最小字段，去掉剪映不认的 `color` / `effects` 字段（固定变速转写到 `metadata.jianying.speed`，FreezeFrame / 曲线变速丢弃并记入 metadata），丢弃无剪映原生 `metadata.jianying.resource` 的转场（记入 dropped_transitions），按协议收敛 canvas.ratio / version / material_id / speed 取值，Stack/Track 非空标记丢弃，同一素材复用 material_id，把所有 RationalTime 统一到时间线帧率（高级选项 fps 可覆盖），保证剪映草稿帧率正确；**不勾选**按 OTIOZ 官方公开标准匹配、转换、应转尽转，完整保留 `effects` / 转场 / 标记 / metadata / global_start_time / 媒体 available_range 与原帧率，不注入剪映专属字段。两种模式均写官方 `version.txt` + `content.otio`，并默认自动找回原始素材封装进 `media/`（缺失时 UI 弹素材链接框） |
| 8 | **JYPACK / 剪映草稿文件夹** | 只读来源 | 解码 JY/ZIP 容器；内置剪映 6.0+ 加密草稿离线解密；可提取 XML |

**全互通**：除只读来源（JYPACK、剪映草稿文件夹）外，所有可写格式两两互转（经 OTIO 中枢）。不再有“OTIO 模式”开关，直接选目标格式即可。
Windows 与 macOS 双端可用，路径 / URL 处理见[第九节](#九双端兼容windows--macos)。

## 二、XML 来源识别与按来源软件优化

- 自动判断 XML 导出软件：**Final Cut Pro X / Premiere Pro / DaVinci Resolve / Final Cut Pro 7**，给出来源、置信度、判断依据（signals）。
- UI 中仅当输入是 XML（`.xml` / `.fcpxml`）时显示「XML 来源软件」下拉（默认自动判断），选完即预览解析结果。
- 识别不是只做标注，而是按软件特性映射 / 丢弃：
  - **变速**：Premiere `Time Remap`、FCP7 `Timeremap`、Resolve `Speed` → OTIO `LinearTimeWarp`；`speed=0` → `FreezeFrame`；无显式滤镜时用 `in/out` 与 `start/end` 比例推断。多关键帧变速曲线 → 丢弃。
  - **转场**：`<transitionitem>` → `otio.schema.Transition`（叠化 / 自定义），仅映射落在切点上的，片头片尾无法定位的丢弃。
  - **Premiere 专有**：`pproTicksIn/Out` 作精确源入出点；`<link>` 链接组跨写回保留并重映射 id。
  - **其它滤镜**（Lumetri Color、基础运动、不透明度等）OTIO 无对应 → 丢弃。
  - 导入报告写入 `timeline.metadata.otio_bridge.xmeml_import`：`mapped` / `dropped` / `dropped_count`。
- 手动指定 `--xml-source` 会覆盖自动判断，并决定解析器与写出风格。

## 三、多时间线

- 支持多时间线来源：FCPXML 多 `<project>`、DRP/DRT、PRPROJ 多序列、JYPACK / 剪映草稿多时间线。
- 命令行：`--timeline-index` 选一条；`--timelines 0,2` 或 `all` 批量导出（每条单独文件，输出到 `<文件名>_timelines/`）。
- Web 控制台：**输入文件下方**有「时间线」复选框下拉菜单，显示 `#序号 · id · 名称 · 帧率/分辨率/时长`，旁边有「全部」勾选。
- 剪映多时间线：`Timelines/project.json` 列出 `main_timeline_id` 与各时间线 `id/name`。

## 四、JYPACK / 剪映草稿 / DRA 素材输出

- 输入 JYPACK、剪映草稿文件夹或 DRA 项目存档时自动检查包内是否含素材：
  - 有素材 → 询问是否输出；确认后输出到 **输出文件同目录**下的 `<时间线名>_clips/` 文件夹。
  - 只输出所选时间线实际引用到的素材；选「全部导出」则每条时间线各自输出自己的 `<时间线名>_clips/`。
- 支持 `.jypack`、ZIP 容器、剪映工程草稿文件夹（如 `D:\JianyingPro Drafts\12月21日`）、DRA 项目存档文件夹，输出逻辑一致。
- DRA 自带的 `MediaFiles/`（媒体和/或代理）在读取时即用于重链：工程里指向已不存在的绝对路径时，按同名文件改指到 `MediaFiles/` 下的文件。

### 封包素材与素材链接（OTIOZ / DRA）

- 目标为 `.otioz` 或 `.dra` 时**默认封包**：自动从时间线引用的原路径取素材；相对路径按 base-dir / 输入目录解析；找不到则在输入目录与用户添加的搜索文件夹里按文件名重链。
- 文件名对不上：用 ffprobe 取候选素材的总帧数 / 时长 / 帧率 / 编码器 / 分辨率 / 时间码，结合时间线里片段使用帧数、素材完整时长（xmeml file/duration、FCPXML asset duration）、源帧率、编码（如有）综合打分，给出强/弱候选与逐条依据；弱匹配在 UI 中必须手动确认。
- Web UI 弹出「素材链接」框：每条素材下方直接列出候选缩略图（点强匹配 / 同名 / 手动项直接选中，点弱匹配弹对比窗口），下拉仍可快速选择；未链接的素材不进包；确认后 `mediaMap` 与 `relinkDirs` 随任务提交。
- **文件搜索视图**（每条素材的「搜索文件…」）：像文件管理器一样列出匹配项并给出缩略图，支持 **列表 / 大图标 / 中图标 / 小图标** 四种视图（记住上次选择）；「添加文件夹…」选定文件夹后按钮变转圈，并实时显示进度（正在扫描哪个目录、已找到多少媒体文件、已探测多少），搜完后有匹配的条目才按需拉取缩略图；也可「手动选择文件…」，选完自动补齐属性。原生选择器不可用时退回网页目录浏览。
- **弱匹配必须在新窗口确认**：点任何弱匹配候选都会弹出「弱匹配 · 人工确认」窗口：上方是**所需文件应当有的属性**（文件名 / 原路径 / 类型 / 片段使用帧数与入点 / 素材总帧数 / 需要时长 / 帧率 / 编码 / 分辨率 / 时间码），下方是每个候选项的大缩略图、评分与依据，以及逐项属性（帧数 / 时长 / 帧率 / 编码 / 分辨率 / **时间码** / 像素格式 / 音频采样率与声道 / 码率 / 大小 / 修改时间），与所需文件逐项比对并用绿 / 黄 / 红标出；点「选用这个」才写进 `mediaMap`。
- 缩略图与属性接口：`GET /api/media/thumb?path=&w=[&t=]`（ffmpeg 抽帧，音频画波形，结果缓存到 `data-dir/thumbs`；缺 ffmpeg 时前端显示类型占位）、`GET /api/media/probe?path=`（单个文件属性）、`GET /api/media/progress`（扫描 / 探测进度）；素材计划额外返回 `scanned`（已扫描的媒体文件数）。
- 封包结果：`.otioz` → `media/<文件名>` 并把 `target_url` 改写为相对路径；`.dra` → `MediaFiles/<文件名>` 并把 `project.drp` 的 `MediaFilePath` 指向随包素材。只打包被时间线引用的素材，重名自动加后缀。
- CLI：`--relink-dir`（可重复）、`--media-map`（JSON）、`--relink-weak`、`--no-copy-media`；`--copy-media` 对 otioz / dra 默认开启。

## 五、兼容性与包容性

- 不同帧率（23.976 / 24 / 25 / 29.97 DF·NDF / 30 / 48 / 50 / 59.94 DF·NDF / 60）、不同分辨率与画幅、
  不同格式与编解码器、多时间线内混合帧率/尺寸、带变速的片段：读取时各自记录片段 rate 与源入出点，
  写 xmeml 时按片段自身帧率换算源入出点，不把不同帧率/尺寸强行当作同一时间线参数。
- 时间码帧率对齐以时间线帧率为准；非整帧时长四舍五入到帧。
- 跨平台媒体引用（POSIX 绝对路径 / Windows 盘符 / UNC / `file://` URL / 包内相对路径）统一由 `src/timerliner/pathspec.py` 解释，
  不依赖本机 `pathlib`，两端结果一致（详见第九节）。

## 六、Web 控制台（UI）

- **服务控制**：页面可「重启服务」（同端口拉起新进程、任务保留、自动重连）与「关闭服务」（中止任务并退出整个服务）。
- **启动 / 关停脚本**：`scripts/start.bat` / `scripts/stop.bat` / `scripts/status.bat`（Windows）与
  `scripts/start.command` / `scripts/stop.command` / `scripts/status.command`（macOS，双击可用）；
  后台启动、等待就绪、自动开浏览器；停止时优雅关闭，超时按 PID 结束进程树；退出码由 CLI 透传。
- **任务列表**：排队 / 运行 / 完成 / 失败 / 已取消 / 已中断；实时日志、取消、重试、打开输出位置、删除记录、清理已结束；持久化到 `tasks.json`，重启后保留。
- **任务类型**：格式转换 convert、检查摘要 inspect、JYPACK 解包 extract。
- **输出控制**：每次任务可指定输出目录与文件名；留空则 `输入文件名 + 新扩展名`；重名自动加 `_1`，可勾选「允许覆盖」。
- **所有浏览按钮调用系统原生文件 / 文件夹选择器**（Windows PowerShell WinForms、macOS `osascript` 系统对话框，兜底 tkinter，再兜底网页目录浏览）；「打开位置」Windows `explorer /select,`、macOS `open -R` / `open`、Linux `xdg-open`。
- **深色 / 浅色主题**：右上角切换并写入 localStorage，首次跟随系统 `prefers-color-scheme`，也可 `?theme=light|dark` 指定。
- **字号**：整体字号已放大（正文 16px，其余控件同步 +2px），小字标签不低于 13px。
- **目标格式自由选择**：下拉列出全部可写格式；输入文件选好后自动识别格式并给出兼容性提示（同格式、写 `.drp` 缺模板、EDL 缺帧率等）。
- **即时预览**：选好输入后自动调用 `/api/detect` 与 `/api/preview`，显示时间线名、fps、轨数、片段数、转场、将映射 / 丢弃项。

## 七、测试与验证

- 时间码测试视频（**外部资源，不在本仓库**）：原 Windows 机器 `D:\PDEVs\otiotest` 下 11 个 **黑底 + 烧录时间码**视频，时长 3 分 01.5 秒，覆盖 23.976–60 fps（含 29.97/59.94 丢帧与非丢帧）；缺少该目录时相关测试自动跳过。
  - 时间码下方**指示色带**每秒变色：每分钟第 1 秒为黄，第 2 秒起红 / 绿交替（`pos = floor(t) % 60`；0 黄；奇红；偶>0 绿）。
  - 验证结果：11/11 视频通过，烧录时间码比对 IoU 最低 0.985，色带颜色 100/100，SMPTE 30 项时间码检查全通过（`verify_report.json`）。
- 单元测试：`python -m pytest tests -q`（macOS 实测 132 通过 / 14 跳过；Windows 上平台相关用例不同，条数会有差异），
  覆盖各格式往返、来源识别与特性映射、多时间线、剪映加密草稿、PRPROJ、JYPACK 素材提取、DRA 读取/重链/写出/素材提取、
  素材评分与重链、OTIOZ/DRA 封包、Resolve XML 负值 start/end 回推、变速曲线识别、OTIOZ 时间参数校验、中文与空格路径、
  Web UI 端到端（含重启 / 关闭服务）、双端兼容（pathspec、写出端 URI 与文件名、包内路径安全、macOS 选择器与打开位置、EDL 换行、CLI 退出码）。

## 八、已知限制

- 互转是**剪辑结构级别**（轨道、片段、源入出点、位置、基础标记、媒体引用）；调色、特效参数、速度曲线、关键帧不跨格式保留。
- 写 `.drp` 必须提供真实 Resolve 工程模板；`.drt` 与 `.prproj` 写出为实验性。
- EDL 只有单层视频通道，多视频轨写出会合并；读回不保留分层。
- AAF 不处理特效、转场、关键帧、复杂描述符与内嵌媒资。
- FCPXML 未做 Apple DTD 联机校验，仅使用 1.7–1.11 共有基础元素。
- 跨平台绝对路径无法凭空互转：macOS 上读到的 `D:\...` 只能按文件名重链；写出的 `.prproj` / `.dra` 媒体路径是原样值。
- xmeml `<pathurl>` 原样写出来源值（不做 file URL 化，保持向后兼容）。
- XML / OTIO / OTIOZ 换行仍随平台（EDL 统一 CRLF）；内容等价，仅字节级差异。
- 素材按内容匹配依赖 `ffprobe`、缩略图依赖 `ffmpeg`（macOS 需 `brew install ffmpeg`）；未安装时 UI 退化为类型占位，候选评分只用文件名与时间线信息。

## 九、双端兼容（Windows / macOS）

- 路径 / URL 统一走 `src/timerliner/pathspec.py`：`basename`（`/` 与 `\` 都是分隔符、URL 解 `%XX`）、
  `local_path`（file URL 盘符前导斜杠两端都去、POSIX 上反斜杠归一、UNC 还原）、
  `to_file_url`（本机存在的路径保持旧行为，其它平台绝对路径按原产平台转 URI，相对路径原样）、
  `sanitize_filename` / `safe_rel_parts` / `safe_join`（落盘文件名双端合法、包内条目不越界）。
- 写出端（FCPXML `src`、AAF `NetworkLocator`、xmeml / prproj 的 `<name>`、OTIOZ 条目名、DRA `MediaFiles`）
  与读取端（OTIOZ 封包、素材重链、DRA 重链、jypack 解包）在两端得到一致结果。
- 包内 ZIP 条目名：UTF-8 标志位优先，其次 UTF-8 / GB18030 / cp437 兜底；盘符条目被清洗成安全相对路径。
- Web 控制台：原生选择器（PowerShell WinForms / `osascript` / tkinter / 网页兜底）、打开位置三分支、
  后台拉起与结束进程树双分支、退出码透传。
- 启动脚本（`scripts/start.*` / `launcher.py`）：解释器优先级 `TIMERLINER_PYTHON` > 项目内 `.venv/bin/python` > `python3` > `python`；
  启动前依据 `config/requirements.txt` 检查全部运行时依赖，缺失时自动创建/修复项目内 `.venv` 并 pip 安装（不改动系统 Python），再切换到该环境启动；
  `python -m timerliner ...` 同样内置依赖检查与自动修复；bash 变量一律写成 `${var}`（中文 locale 下 `$var` 后跟全角字符会解析错）。

### 尚未在真机上验证

- macOS 原生文件选择器与「打开位置」只有单元测试覆盖（AppleScript 语法用 `osacompile` 编译通过），没有在真实图形会话里点击验证。
- 文件搜索视图 / 缩略图 / 转圈进度 / 弱匹配对比窗口已在 macOS 无头 Chrome 上跑通全流程（选文件夹 → 转圈 → 缩略图 → 四种视图 → 对比窗口选用 → 封包成功），Windows 端未实测。
- 路径 / URL 改动未在真实 DRP / DRA / 剪映草稿样本上跑过（样本只在原 Windows 机器上，对应测试在本机跳过）。
- Windows 端本轮未实测（改动集中在跨平台路径层与 macOS 分支）。
