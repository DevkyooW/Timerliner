# 剪映专业版 OTIO 协议备忘（V1.0.0）

来源（2026-12-23 阅读）：

- 使用手册：<https://bytedance.larkoffice.com/wiki/Xb7wwmglkiOdhTk7MhicLJ2En2I> 《剪映专业版OTIO开放草稿协议使用手册》
- 字段规范：<https://bytedance.larkoffice.com/wiki/EaxPwbMESiXoXYkQ0t4cIOeinwf> 《剪映专业版 OTIO 协议 V1.0.0》

> 2026-12-24 已通过飞书文档 `client_vars` 接口分页抓取到**完整**字段规范（6268 个 block，10 章 + 示例 + 约束），
> 全文另存为 [`jianying-otio-v1.0.0-full.md`](jianying-otio-v1.0.0-full.md)。本文件是摘要与实现口径。

## 1. 交换包（OTIOZ）

`.otioz` 是 ZIP 归档，**根目录直接**包含 `content.otio`（不能多套一层目录）：

```
example.otioz
├── content.otio          # 必填：UTF-8 JSON，根对象 Timeline.1
├── media/                # 包内媒体（target_url 为相对 ZIP 根的路径）
│   └── video.mp4
└── extra/
    ├── aigc_info.json    # 可选：已有 AI 生成参数（version 固定数字 2）
    └── account.json      # 可选：平台 UID 条件
```

- 不接受单独 `.otio` 入口；首页「… → 导入外部剪映草稿」选 `.otioz`。
- 包内路径以 ZIP 根为基准：不得绝对路径、冒号、NUL、`..`、符号链接；`target_url` 相对路径按 URL 百分号解码；`source.type=local` 的 `source.path` 必须位于 `media/`。
- 在线媒体：`target_url` 使用公网 HTTPS，不能内嵌用户名/密码；下载超时按「连续 30 秒无数据」判断，不是总时长上限。
- 客户端要求：国内剪映专业版桌面端 ≥ 12.0.0（Windows / macOS）。
- 可选最低版本门槛：`Timeline.metadata.jianying.version` = `a.b.c`（三段数字），低于该门槛阻止导入。

## 2. 时间线结构（content.otio）

| 表达内容 | 位置 | 规则 |
|---|---|---|
| 作品与画布 | `Timeline.1.name`、`metadata.jianying.canvas` | `canvas: {ratio, width, height}` |
| 轨道 | `tracks`（Stack.1）→ `children`（Track.1） | `kind: "Video"` / `"Audio"`；同轨顺序播放，多轨并行 |
| 片段 | `Track.children` 里的 Clip / Gap | Clip.1 用 `media_reference`；Clip.2 用 `media_references` + `active_media_reference_key` |
| 截取范围 | `Clip.source_range.{start_time,duration}` | 秒 = `value ÷ rate`；视频/音频 duration 为变速前源长度；图片/文字/资源 duration 为展示时长 |
| 素材 | `ExternalReference.target_url` | 包内相对路径或 HTTPS 直链；平台素材用 `metadata.jianying.source` |
| 文字/编辑能力 | 对应对象的 `metadata.jianying` | 文字、变换、资源效果等 |

时间规则：

- 时间线位置按前面 Clip / Gap 的**有效播放时长**累加；例如源截取 4s、`speed=2`，播放约 2s；Gap 不随前片段变速；Transition 不推进游标。
- 普通媒体源偏移 = `source_range.start_time` − `available_range.start_time`（无 `available_range` 时减 0）。
- 文字用 `MissingReference.1`，`metadata.jianying` 里带 `material_id`、`text`、`font_size`、`alignment` 等。
- 同一素材复用同一 `material_id`，新增素材用新 UUID；延迟片段在同轨前插 Gap。

## 3. DeepLink 交付

```
videocut://com.ies.videocut/uganchor/anchor_point/import_otio?featureEntry=<URL编码一次的 JSON>
```

JSON 字段名照抄（注意 `sence` 拼写）：

```json
{"sence":"main","feature":"import_otio","feature_context":{"otioz_url":"https://.../basic.otioz"}}
```

- `otioz_url` 可为 `.otioz` / `.zip` 的本地绝对路径，或返回完整 ZIP 的公网 HTTPS 地址。
- 仅剪映首页可唤起；导入进度看右下角任务列表。

## 4. 协议支持范围（字段规范总览可读部分）

支持：交换包；草稿/画布/封面；多 Video/Audio 轨并行、启用/静音；Clip.1/Clip.2/Gap 素材复用与活动引用；
变换/裁剪/四角变形/位移缩放旋转线性关键帧；音量、固定变速、音频淡入淡出；入场/出场/循环动画与混合模式；
Marker.2 点/范围标记、相邻图片/视频资源转场；ExternalReference / MissingReference / 平台来源；
可编辑文字（字体、字号、横竖排版、对齐、描边、阴影、发光、花字、模板等）；sticker / effect / filter；
`aigc_info.json`、`account.json`。

不支持（手册明确列出）：非空标准 OTIO effects、非普通媒体 Clip 标记、非对称转场偏移、曲线变速、富文本分段等。

## 5. 与本工具的关系

- `otio-bridge` 用 OpenTimelineIO 0.18 生成/读取 `content.otio`：OTIO 输出为 `Clip.2`（协议明确支持），
  写入 `.otioz` 时自动补全 `metadata.jianying.canvas` 与每个 Clip 的 `metadata.jianying.material_id`。
- OpenTimelineIO 0.18 会给 Stack/Track/Clip/Gap 序列化 `"color": null`（协议 V1.0.0 没有该字段），
  剪映导入会报「不支持color」；写 `.otioz` 时会移除所有 OTIO 对象的 `color` 字段（普通 `.otio` 不受影响）。
- 同样的原因，剪映对标准 OTIO 的 `effects` 字段整字段拒绝（报「不支持effects」，协议 9.2 也列为不支持「非空标准 OTIO effects」）。
  协议把**固定变速**放在 `Clip.metadata.jianying.speed`（0.1～100，视频 / 音频都支持，协议 5.2.2 / 5.4.2），
  且 `source_range.duration` 是**变速前源截取长度**，播放时长 = 源时长 ÷ speed（协议 4.4）。
  本工具各适配器（xmeml / fcpxml）约定 `source_range.duration` = 播放时长、变速用 `LinearTimeWarp`，所以写 `.otioz` 时：
  `LinearTimeWarp.time_scalar` → `metadata.jianying.speed`，同时把 `source_range.duration` × speed（转回源长度）；
  读 `.otioz` 时反之：duration ÷ speed，并补一个 `LinearTimeWarp`，保证 otioz 往返和转其它格式时长一致。
  记入 `metadata.otio_bridge.otioz_mapped_speed`；FreezeFrame（speed=0，协议不支持 0 倍速）与曲线变速丢弃。
  丢弃的 effects 记录到 `metadata.otio_bridge.otioz_dropped_effects`（schema / name / time_scalar / source / mapped_to）。
  空 `markers` 数组与 ExternalReference 的空 `available_range` / `available_image_bounds` 也会去掉。
- 协议约束收敛（`_sanitize_jianying_metadata`，写 `.otioz` 时执行）：
  - `global_start_time` 只能省略或 null（3.1），非零时移除；
  - `metadata.jianying.canvas.ratio` 只能取 original / 16:9 / 9:16 / 1:1 / 4:3 / 3:4 / 4:5 / 21:9 / 2.35:1 / 1.85:1 / 3:2 / 2:3（3.3）；
    非枚举值且 width/height 已知时直接省略 ratio（宽高优先）；
  - `metadata.jianying.version` 必须是 `a.b.c`（1.3），`material_id` 必须是 UUID（5.1.3），否则重生成 / 移除；
  - `metadata.jianying.speed` 不在 0.1～100 时移除（5.2.2）；
  - Stack / Track 的 `markers` 只能省略或 []（3.4 / 3.5），非空时丢弃并记到 `otioz_dropped_markers`；
    Clip 的 `markers` 统一成 `Marker.2`、颜色取协议枚举（PINK / RED / ORANGE / YELLOW / GREEN / CYAN / BLUE / PURPLE / MAGENTA / BLACK / WHITE）。
- 剪映不接受时长为 0 的条目（报「时间参数无效，请检查起点、时长和帧率」）：写 `.otioz` 时剔除 duration ≤ 0 的
  Clip / Gap（记入 `metadata.otio_bridge.otioz_dropped_zero_duration`）、去掉空轨道（`otioz_dropped_empty_tracks`），
  并把 RationalTime 里恰好为整数的 value / rate 写成整数（`24`、`368`，与协议示例一致）。
- **时间线帧率**：协议没有独立的项目帧率字段，剪映草稿帧率只能从 `RationalTime.rate` 读取。混合帧率时间线
  （如 23.976 素材 + 25 空隙 + 30 片段）不统一 rate 时，剪映会按第一条时间值推断，导致草稿帧率与预期不符。
  写 `.otioz` 时以时间线帧率（`Timeline.metadata.otio_bridge.rate`，可由 `--fps` / UI 高级选项 fps 覆盖）为基准，
  把所有 `RationalTime`（Clip / Gap source_range、Marker、Transition 偏移、available_range）换算为
  `value = round(秒数 × 帧率)`（秒数不变，正时长保底 1 帧），并写入 `metadata.otio_bridge.otioz_timeline_rate`
  （`fps` / `source` / `rescaled_times`）。
- 剪映专业版 12.1.0.15067 实测：不带剪映原生 `metadata.jianying` 的 `Transition.1`（即使是标准 OTIO 的
  `SMPTE_Dissolve`）导入会报「草稿数据校验失败，请检查字段和格式」。协议 5.9 要求 `Transition.metadata.jianying.resource`
  必填（`resource_id` / `effect_id` 真实非空、`panel_id` 通常 `transition`），且转场只能位于同一 Video 轨相邻两个启用的
  普通图片 / 视频片段之间（不能跨 Gap / 转场），`in_offset == out_offset > 0`，`in+out ≤ 任一邻片段实际时长的一半`
  （实际时长按 speed 折算）。写 `.otioz` 时丢弃来自 xmeml / FCPXML / EDL 等外部格式的转场，记录到
  `timeline.metadata.otio_bridge.otioz_dropped_transitions`；只有同时带合法 `metadata.jianying.resource` 且满足上述条件的转场保留。
  转场不占时间线时长，丢弃后相邻片段直接硬切。
- 同一 `target_url` 的多个 Clip 复用同一个 `metadata.jianying.material_id`（协议 5.1.3 要求同 UUID 声明一致）；ZIP 根目录同时写
  `version.txt`（`1.0.0`，可选文件，协议明确不控制导入版本；与官方 `basic.otioz` 示例一致）。
- 图片 / 文字 / 资源在 Video 轨；音频在 Audio 轨。协议 5.3 / 5.5 说图片、文字不支持 volume / speed，资源不支持非零源入点。
- `--copy-media` 会把引用到的本地媒体复制到 ZIP 的 `media/`，并把 `target_url` 改写为 `media/<文件名>`。
- 读取兼容协议示例里的 `Clip.1`（`media_reference`）与 `MissingReference.1` 的文字字段。

## 6. 剪映 JYPACK 容器（读取/提取用）

- `.jypack` 是剪映「备份至本地 → 备份草稿及素材」的原生包：**JY/ZIP 容器**。
  把 ZIP 签名 `PK\x03\x04 / PK\x01\x02 / PK\x05\x06 / PK\x06\x06 / PK\x06\x07` 的前两位替换为 `JY` 即为其格式；
  还原成 ZIP 后可正常读取，含 `draft_content.json`（或 `draft_info.json`）、媒体文件等。
- 草稿素材路径可能是占位符 `##_draftpath_placeholder_<id>_##\media\x.mp4`，解析时去掉占位符前缀。
- 剪映 6.0+ 的 `draft_content.json` 可能被加密（非明文 JSON）；本工具会识别并在 `inspect` 中标记
  `timeline_encrypted: true`，转换时给出明确错误。解密需剪映本机 `videoeditor.dll`，不在本项目范围。
- `jypack extract` 会解开容器并提取内部 `.xml`（如 `target_draft.xml` / `current_draft.xml`），
  `jypack xml` 可把草稿时间线转成 FCPXML / Premiere-DaVinci XML / OTIO。
