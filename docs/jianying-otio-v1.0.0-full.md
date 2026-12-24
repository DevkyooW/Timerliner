# 剪映专业版 OTIO 协议 V1.0.0（全文）

来源：<https://bytedance.larkoffice.com/wiki/EaxPwbMESiXoXYkQ0t4cIOeinwf>

抓取日期：2026-12-24。正文按飞书文档 block 顺序还原（表格转 Markdown），仅作本地阅读与实现依据；原文档是权威来源，如有出入以原文档为准。

---

本文是《剪映专业版 OTIO 协议 V1.0.0》的字段规范，定义支持的功能、素材类型与子协议字段。首次接入请先阅读 《剪映专业版 OTIO 开放草稿协议使用手册》，运行最小示例后再按本规范扩展。

第 5 章按视频、图片、音频、文字、贴纸分别集中介绍各类素材的基础定义和编辑字段；特效、滤镜、转场也独立成节。引用、来源与资源描述列为公共协议。每项字段包含路径、类型、必填性、默认值和约束。

文档版本：V1.0.0。OTIOZ 以 ZIP 封装 content.otio 与可选媒体、附加文件；content.otio 使用 OTIO 时间线结构，metadata.jianying 与 extra/ 表达剪映扩展能力。

# 协议范围与功能总览

## 1.1 当前协议支持的功能

| 分类 | 子协议 | 支持功能 |
|---|---|---|
| 交换包 | OTIOZ / ZIP | 时间线、普通媒体和附加文件 |
| 草稿 | Timeline、画布、封面 | 草稿名、画布比例 / 尺寸、图片封面、额外素材声明 |
| 轨道 | Stack、Track | 多条 Video / Audio 轨并行、片段顺序与留白、轨道启用 / 静音 |
| 片段 | Clip.1、Clip.2、Gap | 素材复用、活动媒体引用、源截取与播放时长 |
| 画面编辑 | 变换、裁剪、四角变形、基础关键帧 | 位置、双轴缩放、旋转、翻转、矩形裁剪、静态四角坐标；视频 / 图片 / 文字 / 资源贴纸的位移、缩放、旋转线性关键帧 |
| 声音与速度 | 音量、固定变速、音频淡入淡出、音量关键帧 | 视频 / 音频音量与固定倍率；仅独立 Audio Clip 支持淡入淡出和线性音量关键帧 |
| 动画与混合 | 动画项、资源混合模式 | 画面支持入场、出场与组合动画。普通文字和资源贴纸支持入场、出场与循环动画。文字模板沿用模板内置动画。 |
| 标记与转场 | Marker.2、Transition.1 | 普通媒体 Clip 点 / 范围标记；相邻图片 / 视频资源转场 |
| 素材来源 | ExternalReference、MissingReference、source | 包内文件、HTTPS、即梦平台来源、vimo 平台来源；普通媒体类型按真实素材确定 |
| 文字 | 可编辑文字及样式对象 | 字体、字号、横竖排、对齐、粗细、斜体、下划线、间距、背景、描边、阴影、弯曲、发光、气泡、花字与文字模板 |
| 贴纸与效果 | sticker、effect、filter | 资源贴纸、全局画面特效、全局滤镜 |
| AI 信息 | aigc_info.json | 已有产物的提示词、模型参数和参考素材关联 |
| 账号条件 | account.json | 一组剪映 / 即梦 / 小云雀平台 UID 条件 |
## 1.2 协议类型、字段与单位约定

| 约定 | 定义 |
|---|---|
| string | JSON 字符串；ID、UUID、URL 与枚举均以字符串填写 |
| number | 有限 JSON 数值；不得填写 NaN、Infinity 或数值字符串 |
| integer | 无小数部分的 JSON 数值；额外范围见各字段 |
| boolean | JSON true / false |
| object / array | JSON 对象 / 数组；不等同于字符串或 null |
| 必填 / 条件必填 / 可选 | 条件必填由对象类型、启用状态或关联用途决定；无需求的可选字段直接省略 |
| — | 没有统一默认值，或默认值不适用于该必填字段 |
| OTIO 时间 | RationalTime.value ÷ rate 为秒；TimeRange 描述源范围或持续时间 |
| 微秒 / 毫秒 | 1 秒 = 1000000 微秒 = 1000 毫秒；动画与淡入淡出用微秒，AI duration 用毫秒 |
| 字段路径 | 章节先给出所属对象路径；表内使用相对字段名，[] 表示数组元素 |
## 1.3 版本字段

| 版本项 | 含义 |
|---|---|
| V1.0.0 | 本协议文档版本，不是 JSON 字段 |
| OTIO_SCHEMA | 对象 schema 标识，例如 Timeline.1、Clip.2；不同对象分别填写 |
| Timeline.metadata.jianying.version | 可选最低剪映版本门槛，三段数字 a.b.c；不表示所有协议功能的开放版本 |
| extra/aigc_info.json.version | AI 附加文件 schema 版本，固定为数字 2 |
| version.txt | 可选文件；本协议不以其内容控制导入版本 |
# OTIOZ 交换包协议

## 2.1 文件与目录

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| content.otio | UTF-8 JSON 对象 | 必填 | — | ZIP 根目录；根对象为 Timeline.1 |
| media/ | 目录及媒体文件 | 条件必填 | — | 存在包内媒体引用时提供对应真实文件；全在线 / 平台来源可省略 |
| extra/aigc_info.json | UTF-8 JSON 对象 | 可选 | 无 AI 附加信息 | 仅此路径用于已有生成记录 |
| extra/account.json | UTF-8 JSON 对象 | 可选 | 无额外账号条件 | 仅此路径用于单组平台 UID 条件 |
| version.txt | 文件 | 可选 | — | 不参与本协议字段或版本校验 |
```
example.otioz
├── content.otio
├── media/
│   ├── video.mp4
│   └── reference.png
└── extra/
    ├── aigc_info.json
    └── account.json
```

## 2.2 路径与入口约束

包内路径以 ZIP 根目录为基准，不额外套一层目录。不允许绝对媒体路径、冒号、NUL、.. 路径段、符号链接或越界访问；显式 source.type=local 的 path 必须位于 media/。ExternalReference.target_url 中的包内相对路径按 URL 百分号解码，source.path 为直接相对路径。

交换包为包含 content.otio 的 ZIP 归档。首页手动导入接受 .otioz。DeepLink 的 otioz_url 接受以 .otioz 或 .zip 结尾的本地绝对路径，也接受返回完整 ZIP 归档的公网 HTTPS 地址。整包 URL 和普通媒体 URL 均须使用公网 HTTPS，且不得包含用户名或密码。每次重定向后的地址均须满足相同约束。普通媒体须提供实际文件。剪映字体、动画、贴纸等通过资源描述引用。

# 草稿与轨道协议

## 3.1 Timeline.1 · 草稿

所属路径：content.otio。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| OTIO_SCHEMA | string | 必填 | — | 固定 Timeline.1 |
| name | string | 可选 | 日期名称 | 草稿名；去除首尾空白，空值按日期命名 |
| tracks | Stack.1 object | 必填 | — | 唯一轨道容器，不是 Track 数组 |
| metadata | object | 可选 | — | 元数据容器 |
| metadata.jianying | object | 可选 | — | 草稿扩展对象，见 3.2 |
| global_start_time | null | 可选 | 从零开始 | 仅省略或 null；不支持全局起点 |
## 3.2 草稿扩展

所属路径：Timeline.metadata.jianying。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| version | string | 可选 | 无额外版本门槛 | 最低客户端版本；三段数字 a.b.c，逐段数字比较 |
| canvas | object | 可选 | 默认画布 | 画布协议，见 3.3 |
| cover | UUID string | 可选 | 无指定封面 | 引用已声明的普通图片 material_id；不允许视频、文字、音频或贴纸 |
| media_references | MediaReference object[] | 可选 | [] | 仅封面 / AI 参考等额外素材声明；不自动创建 Clip |
## 3.3 画布协议

所属路径：Timeline.metadata.jianying.canvas。下表字段相对该对象填写。

未指定宽高时，2.35:1 / 1.85:1 / 3:2 / 2:3 对应 2538×1080 / 1998×1080 / 1620×1080 / 720×1080。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| ratio | string | 可选 | 默认画布比例 | original / 16:9 / 9:16 / 1:1 / 4:3 / 3:4 / 4:5 / 21:9 / 2.35:1 / 1.85:1 / 3:2 / 2:3；未指定尺寸时生效 |
| width | integer | 可选 | 当前 / 默认宽度 | 像素宽度，1～2147483647；提供任一尺寸即采用自定义画布，优先于 ratio |
| height | integer | 可选 | 当前 / 默认高度 | 像素高度，1～2147483647；建议与 width 一起提供 |
## 3.4 Stack.1 · 轨道容器

所属路径：Timeline.tracks。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| OTIO_SCHEMA | string | 必填 | — | 固定 Stack.1 |
| children | Track.1 object[] | 必填 | — | 只允许一层 Track；数组顺序为轨道编排顺序，各轨道并行 |
| name | string | 可选 |  | 标准名称；Stack / Track 名称不定义剪映轨道显示名 |
| metadata | object | 可选 | — | OTIO 元数据容器；剪映业务字段只使用本文声明的 jianying 子集 |
| enabled | boolean | 可选 | true | false 不创建所属对象下的片段 |
| source_range | null | 可选 | 无裁剪 | 仅可省略或 null；不支持容器 / 轨道裁剪 |
| effects | array | 可选 | [] | 仅可省略或 []；不支持标准效果对象 |
| markers | array | 可选 | [] | 仅可省略或 []；不支持容器 / 轨道标记 |
## 3.5 Track.1 · 轨道

所属路径：Timeline.tracks.children[]。下表字段相对该对象填写。

每轨从零开始；Clip / Gap 的有效时长依次累加，无独立 target_start 或 track_index 字段。Transition 不推进游标。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| OTIO_SCHEMA | string | 必填 | — | 固定 Track.1 |
| kind | string | 可选 | Video | Video / Audio；文字、图片、贴纸、全局特效 / 滤镜使用 Video |
| children | object[] | 必填 | — | 顺序 Clip.1 / Clip.2 / Gap.1；Video 轨可加入符合条件的 Transition.1 |
| name | string | 可选 |  | 标准名称；Stack / Track 名称不定义剪映轨道显示名 |
| metadata | object | 可选 | — | OTIO 元数据容器；剪映业务字段只使用本文声明的 jianying 子集 |
| enabled | boolean | 可选 | true | false 不创建所属对象下的片段 |
| source_range | null | 可选 | 无裁剪 | 仅可省略或 null；不支持容器 / 轨道裁剪 |
| effects | array | 可选 | [] | 仅可省略或 []；不支持标准效果对象 |
| markers | array | 可选 | [] | 仅可省略或 []；不支持容器 / 轨道标记 |
## 3.6 轨道控制扩展

所属路径：Track.metadata.jianying。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| muted | boolean | 可选 | false | true 令整轨静音，保留画面与各 Clip 音量；取消静音后恢复原片段音量 |
# 片段与时间协议

本章定义所有素材共用的 Clip / Gap 结构和时间对象。具体素材的变换、声音、动画、标记与转场字段集中在第 5 章各素材类型下。

## 4.1 Clip.1 · 单素材片段

所属路径：Track.children[]。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| OTIO_SCHEMA | string | 必填 | — | 固定 Clip.1 |
| media_reference | MediaReference object | 必填 | — | 单一素材引用，见第 5 章 |
| name | string | 可选 |  | 标准片段名称；素材显示名使用媒体引用 name |
| enabled | boolean | 可选 | true | false 不创建 Clip，但仍保留其时间占位 |
| source_range | TimeRange.1 object / null | 条件必填 | available_range | 源截取范围；省略 / null 时使用活动引用 available_range，二者至少一项有效 |
| metadata | object | 可选 | — | 元数据容器 |
| metadata.jianying | object | 可选 | — | 片段编辑扩展，按第 5 章对应素材类型填写 |
| effects | array | 可选 | [] | 仅可省略或 [] |
| markers | Marker.2 object[] | 可选 | [] | 只适用于普通图片、视频、音频；见第 5 章对应视频 / 图片 / 音频标记字段 |
## 4.2 Clip.2 · 活动素材片段

所属路径：Track.children[]。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| OTIO_SCHEMA | string | 必填 | — | 固定 Clip.2 |
| media_references | object<string, MediaReference> | 必填 | — | 以引用名称为键、媒体引用为值的字典。所有引用均须符合第 5.1 节的协议，导入时仅使用活动键对应的引用。 |
| active_media_reference_key | string | 可选 | DEFAULT_MEDIA | 键必须存在，且对应有效 MediaReference |
| name | string | 可选 |  | 标准片段名称；素材显示名使用媒体引用 name |
| enabled | boolean | 可选 | true | false 不创建 Clip，但仍保留其时间占位 |
| source_range | TimeRange.1 object / null | 条件必填 | available_range | 源截取范围；省略 / null 时使用活动引用 available_range，二者至少一项有效 |
| metadata | object | 可选 | — | 元数据容器 |
| metadata.jianying | object | 可选 | — | 片段编辑扩展，按第 5 章对应素材类型填写 |
| effects | array | 可选 | [] | 仅可省略或 [] |
| markers | Marker.2 object[] | 可选 | [] | 只适用于普通图片、视频、音频；见第 5 章对应视频 / 图片 / 音频标记字段 |
## 4.3 Gap.1 · 留白

所属路径：Track.children[]。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| OTIO_SCHEMA | string | 必填 | — | 固定 Gap.1 |
| source_range | TimeRange.1 object | 必填 | — | duration 决定留白时长；不进行素材裁剪 |
| name | string | 可选 |  | 标准名称 |
| metadata | object | 可选 | — | 元数据，不定义 Gap 编辑扩展 |
| enabled | boolean | 可选 | true | Gap 始终保留时长，不因 false 消除留白 |
| effects | array | 可选 | [] | 仅可省略或 [] |
| markers | array | 可选 | [] | 仅可省略或 [] |
## 4.4 TimeRange.1 · 时间范围

所属路径：Clip.source_range / Gap.source_range / MediaReference.available_range / Marker.marked_range。下表字段相对该对象填写。

视频 / 音频 source_range.duration 是变速前的源截取长度；图片、文字与资源是展示时长。普通媒体源偏移为 source_range.start_time 减 available_range.start_time（没有 available_range 时减 0），不得为负或超出媒体范围；资源不支持非零源入点。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| OTIO_SCHEMA | string | 必填 | — | 固定 TimeRange.1 |
| start_time | RationalTime.1 object | 必填 | — | 素材源起点；标记中为源时间位置；Gap / 文字 / 资源仍按完整时间对象提供 |
| duration | RationalTime.1 object | 必填 | — | Clip / Gap 持续时间必须为正；Marker 允许 0 表示点标记 |
## 4.5 RationalTime.1 · 时间值

所属路径：TimeRange.start_time / TimeRange.duration / Transition.in_offset / Transition.out_offset。下表字段相对该对象填写。

时间换算为整数微秒，round(秒数×1000000)。非负时间范围上限为 9007199254740991 微秒；Clip / Gap 换算时长至少 1 微秒。4 秒源片段 speed=2 时播放约 2 秒，后续片段按实际播放时长衔接，Gap 不随前片段变速。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| OTIO_SCHEMA | string | 必填 | — | 固定 RationalTime.1 |
| value | number | 必填 | — | 有限数值，秒数=value/rate；不是直接的毫秒 / 微秒 |
| rate | number | 必填 | — | 有限正数；可使用 1 表示秒或帧率表示帧数 |
# 素材协议

按素材类型查阅：视频、图片、音频、文字、贴纸的素材定义与编辑字段分别集中在 5.2～5.6；特效、滤镜与转场见 5.7～5.9。共用的引用、来源与资源字段见 5.1。

## 5.1 素材公共协议

### 5.1.1 ExternalReference.1 · 文件 / URL 引用

所属路径：Clip.media_reference / Clip.media_references.<key> / Timeline.metadata.jianying.media_references[]。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| OTIO_SCHEMA | string | 必填 | — | 固定 ExternalReference.1 |
| target_url | string | 必填 | — | 非空包内相对文件路径，或返回实际媒体文件的公网 HTTPS 直链。路径及在线地址须符合 2.2 的约束。 |
| name | string | 可选 | 文件名 | 素材显示名；空值从文件名回退 |
| available_range | TimeRange.1 object | 条件必填 | 无显式可用范围 | Clip 缺少 source_range 时必填；见 4.4 |
| metadata | object | 可选 | — | 元数据容器 |
| metadata.jianying | object | 可选 | — | 素材扩展，见 5.1.3 |
### 5.1.2 MissingReference.1 · 平台 / 文字 / 资源引用

所属路径：Clip.media_reference / Clip.media_references.<key> / Timeline.metadata.jianying.media_references[]。下表字段相对该对象填写。

普通平台 / 显式来源媒体填 source；可编辑文字填 text；资源贴纸 / 特效 / 滤镜填 material_type 与 resource。文字不得同时提供 source。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| OTIO_SCHEMA | string | 必填 | — | 固定 MissingReference.1 |
| name | string | 可选 |  | 素材显示名 |
| available_range | TimeRange.1 object | 条件必填 | 无显式可用范围 | Clip 无 source_range 时作为时间范围 |
| metadata | object | 必填 | — | 元数据容器 |
| metadata.jianying | object | 必填 | — | source、text 或资源类型用于描述真实内容 |
### 5.1.3 媒体引用扩展索引

所属路径：MediaReference.metadata.jianying。下表字段相对该对象填写。

普通 Video 类媒体依据真实文件区分图片 / 视频；Audio 类按音频使用。文字属性只允许与 text 一起填写。普通素材同一 UUID 可跨多个 Clip 复用。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| version | string | 可选 | — | 若填，三段数字；独立最低版本门槛只使用 Timeline 根字段 |
| material_id | UUID string | 条件必填 | 未指定标识 | 封面 / AI 引用时必填；同 UUID 的类型、来源及素材属性必须一致 |
| kind | string | 可选 | Video | Video / Audio；额外媒体声明中用于归类，轨道内由 Track.kind 决定 |
| source | object | 条件必填 | 无显式来源 | MissingReference 普通媒体来源，见 5.1.4～5.1.7 |
| material_type | string | 可选 | 普通素材 | 普通素材为空 / 省略；sticker / effect / filter 见对应贴纸 / 特效 / 滤镜协议 |
| resource | 资源片段 object | 条件必填 | 无资源描述 | sticker / effect / filter 必填，见 5.1.9 |
| text | string | 条件必填 | 非文字 | 存在时为文字，字段见 5.5 |
### 5.1.4 source · 包内文件

所属路径：MissingReference.metadata.jianying.source（type=local）。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| type | string | 必填 | — | 固定 local |
| path | string | 必填 | — | media/ 内真实存在的相对媒体文件；遵守 2.2 路径约束 |
### 5.1.5 source · HTTPS 文件

所属路径：MissingReference.metadata.jianying.source（type=url）。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| type | string | 必填 | — | 固定 url |
| url | string | 必填 | — | 返回实际媒体文件的公网 HTTPS 直链，须符合 2.2 的在线地址约束。 |
### 5.1.6 source · 即梦素材

所属路径：MissingReference.metadata.jianying.source（type=dreamina）。下表字段相对该对象填写。

对应账号需有素材访问权限；data_id、project_id 与 source.resource_id 不属于此子协议，不得替代 item_id。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| type | string | 必填 | — | 固定 dreamina |
| item_id | string | 必填 | — | 非空即梦生成条目 ID；不是 data_id / project_id / resource_id |
| media_type | string | 可选 | 按素材归类 | image / video / audio；Audio 归类按音频来源，其余引用填 audio 才指定音频查询 |
### 5.1.7 source · Vimo 素材

所属路径：MissingReference.metadata.jianying.source（type=vimo）。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| type | string | 必填 | — | 固定 vimo |
| resource_id | string | 必填 | — | 非空 vimo 来源的素材资源 ID；需有效且可访问 |
### 5.1.8 样式资源字段

所属路径：文字 font / glow.resource / animations[].resource。下表字段相对该对象填写。

资源类型须匹配使用场景。不允许以本地字体文件或包内效果文件替代资源描述。source_platform 是资源来源枚举，与账号平台和操作系统无关。资源类能力是可选扩展；仅在资源提供方已给出可用的完整资源描述时接入，不可直接使用示例占位 ID。尚未取得资源描述时，可先使用普通图片、视频、音频和可编辑文字生成工程。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| resource_id | string | 必填 | — | 真实非空资源 ID |
| effect_id | string | 必填 | — | 真实非空 Effect ID；可能与 resource_id 不同 |
| panel_id | string | 必填 | — | 字体 fonts；文字动画 text；贴纸动画 sticker；画面动画 video；发光 text_glow |
| source_platform | integer | 可选 | 0 | 0 / 1；与资源提供方给出的 source_platform 一致 |
| category_id | string | 可选 |  | 资源分类 ID |
| name | string | 可选 |  | 资源描述名称 |
### 5.1.9 资源片段字段

所属路径：MissingReference.metadata.jianying.resource（sticker / effect / filter）。下表字段相对该对象填写。

资源须真实、可访问且适用于目标平台；无需在包内提供资源目录。source / target_url 不用于填写剪映效果资源的文件路径。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| resource_id | string | 必填 | — | 真实非空资源 ID |
| effect_id | string | 必填 | — | 真实非空 Effect ID；需与资源匹配 |
| panel_id | string | 条件必填 | 未指定 | 真实资源面板；来源类型 0 的资源无法直接复用时必填 |
| source_platform | integer | 可选 | 0 | 0 / 1；与资源提供方给出的 source_platform 一致 |
| category_id | string | 可选 |  | 资源分类 ID |
| value | number | 可选 | 1 | 0～1，资源作用强度 |
| adjust_params | object[] | 可选 | [] | 道具调节参数项，见 5.1.10 |
### 5.1.10 资源调节项字段

所属路径：MissingReference.metadata.jianying.resource.adjust_params[]。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| name | string | 必填 | — | 非空参数名，须属于该道具 |
| value | number | 必填 | — | 有限数值，当前参数值；按道具范围填写 |
| default_value | number | 必填 | — | 有限数值，参数默认值 |
## 5.2 视频素材协议

### 5.2.1 视频 · 基础定义

所属路径：MediaReference.metadata.jianying。媒体引用公共字段见 5.1；播放时间范围由 Clip.source_range 给出。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| material_id | UUID string | 关联封面 / AI 时必填 | 未指定标识 | 所属 MediaReference.metadata.jianying；同一 UUID 的声明必须一致 |
| kind | string | 可选 | Video | 额外声明使用 Video；轨道内素材放在 Video Track |
| material_type | string | 可选 | 省略 / 空 | 普通媒体不填写 video、audio、image 等不存在的枚举 |
| source | object | MissingReference 条件必填 | — | 普通视频放在 Video Track；支持包内文件、HTTPS，以及有效的即梦 / vimo 视频来源。截取范围是变速前的源内容，播放时长随 speed 改变。；ExternalReference 直接填写 target_url |
普通视频放在 Video Track；支持包内文件、HTTPS，以及有效的即梦 / vimo 视频来源。截取范围是变速前的源内容，播放时长随 speed 改变。

### 5.2.2 片段编辑字段

所属路径：Clip.metadata.jianying。下表字段相对该对象填写。

基础画面关键帧所属路径：Clip.metadata.jianying.keyframes，与 clip 同级。适用于视频、普通图片、文字（含文字模板的整体变换）和资源 sticker。各属性 / 轴独立填写，采用线性插值。keyframes 若填写须为非空对象；transform / scale 若填写须为非空轴对象，各点数组非空。每点仅包含 time_us 与 value。

| 字段（相对 keyframes） | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| transform.x / transform.y | object[] | 可选 | 不添加该轴关键帧 | value 为有限数值，坐标与 clip.transform 相同 |
| scale.x / scale.y | object[] | 可选 | 不添加该轴关键帧 | value 为有限正缩放倍率；各轴独立 |
| rotation | object[] | 可选 | 不添加旋转关键帧 | value 为有限数值，单位度 |
| 各点 time_us | integer | 必填 | — | 相对片段播放起点的微秒；0～9007199254740991；同一数组严格递增且小于变速后的实际播放时长 |
| 各点 value | number | 必填 | — | 取值按所属属性约束；不支持自定义插值曲线 |
```
{"keyframes":{"transform":{"x":[{"time_us":0,"value":-0.5},{"time_us":1000000,"value":0.5}]},"scale":{"x":[{"time_us":0,"value":1},{"time_us":1000000,"value":1.2}]},"rotation":[{"time_us":0,"value":0},{"time_us":1000000,"value":15}]}}
```

上例写入 Clip.metadata.jianying，片段实际播放时长须大于 1000000 微秒。视频 / 音频固定变速时，播放时长按源截取长度除以 speed 计算，并以导入后的有效片段范围再次校验。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| version | string | 可选 | — | 三段数字 a.b.c；独立最低版本门槛只使用 Timeline 根字段 |
| clip | object | 可选 | 默认变换 | 视觉片段变换，见 5.2.3 |
| volume | number | 可选 | 1 | 视频 / 音频；有限非负音量倍率，1 为原音量（0 dB），0 为静音 |
| speed | number | 可选 | 1 | 视频 / 音频；有限倍率 0.1～100，不含曲线变速 |
| crop | object | 可选 | 无裁剪 | 普通视频 / 图片矩形裁剪，见 5.2.5 |
| corner_pin | object | 可选 | 无变形 | 普通视频 / 图片、资源 sticker 四角变形，见 5.2.6 |
| animations | object[] | 可选 | [] | 画面、文字、资源 sticker 动画，见 5.2.7 |
| mix_mode | 样式资源 object | 可选 | 无指定混合模式 | 普通视频 / 图片混合模式，panel_id=mix；见 5.2.8 |
| keyframes | object | 可选 | 不添加关键帧 | 位移 X/Y、缩放 X/Y、旋转；字段与约束见 5.2.2 的关键帧说明 |
### 5.2.3 位置 / 缩放 / 旋转 / 翻转

所属路径：Clip.metadata.jianying.clip。下表字段相对该对象填写。

视频支持本表视觉变换；坐标为画布归一化坐标。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| transform | object | 可选 | 默认位置 | 画布位置，见 5.2.4 |
| scale | object | 可选 | 原始大小 | 双轴正倍率，见 5.2.4 |
| rotation | number | 可选 | 0 | 有限数值，单位度 |
| flip | object | 可选 | 不翻转 | 水平 / 垂直翻转，见 5.2.4 |
### 5.2.4 变换嵌套字段

所属路径：Clip.metadata.jianying.clip。下表字段相对该对象填写。

transform 使用画布归一化坐标，不使用像素；与 crop、corner_pin 的素材坐标分别定义。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| transform.x | number | 可选 | 0 | 有限数值；画布中心原点，X 向右 |
| transform.y | number | 可选 | 0 | 有限数值；画布中心原点，Y 向上 |
| scale.x | number | 可选 | 1 | 有限正数；水平缩放 |
| scale.y | number | 可选 | 1 | 有限正数；垂直缩放 |
| flip.horizontal | boolean | 可选 | false | 水平翻转 |
| flip.vertical | boolean | 可选 | false | 垂直翻转 |
### 5.2.5 矩形裁剪

所属路径：Clip.metadata.jianying.crop。下表字段相对该对象填写。

视频支持自由矩形裁剪；四个边界均必填，原点为素材左上角。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| left | number | 必填 | — | 有限值 0～1；必须小于 right |
| top | number | 必填 | — | 有限值 0～1；必须小于 bottom |
| right | number | 必填 | — | 有限值 0～1；必须大于 left |
| bottom | number | 必填 | — | 有限值 0～1；必须大于 top |
### 5.2.6 四角变形

所属路径：Clip.metadata.jianying.corner_pin。下表字段相对该对象填写。

视频支持静态四角坐标；素材中心为原点，X 向右、Y 向下，未指定点使用矩形默认值。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| enabled | boolean | 可选 | true | false 保留所填坐标并关闭变形 |
| upper_left | object | 可选 | (-1,-1) | 左上角；出现时 x / y 均必填 |
| upper_right | object | 可选 | (1,-1) | 右上角；出现时 x / y 均必填 |
| lower_left | object | 可选 | (-1,1) | 左下角；出现时 x / y 均必填 |
| lower_right | object | 可选 | (1,1) | 右下角；出现时 x / y 均必填 |
| upper_left.x | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| upper_left.y | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| upper_right.x | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| upper_right.y | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| lower_left.x | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| lower_left.y | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| lower_right.x | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| lower_right.y | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
### 5.2.7 入场 / 出场 / 组合动画

所属路径：Clip.metadata.jianying.animations[]。下表字段相对该对象填写。

视频动画 type 为 in / out / group，panel_id=video；同一 type 最多一项，三段总时长不超过实际播放时长。in 从起点开始，out 从终点倒推，group 从 in 结束后开始。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| type | string | 必填 | — | in / out / group；同类最多一项 |
| duration_us | integer | 必填 | — | 正整数微秒；不超过有效播放时长及 9007199254740991 |
| resource | 样式资源 object | 必填 | — | 真实动画资源，字段见 5.1.8 |
### 5.2.8 资源混合模式

所属路径：Clip.metadata.jianying.mix_mode。下表字段相对该对象填写。

仅普通视频 / 图片支持；这是资源对象，不接受 multiply 等单一模式字符串。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| resource_id | string | 必填 | — | 真实混合模式资源 ID |
| effect_id | string | 必填 | — | 真实 Effect ID；不得假定等于 resource_id |
| panel_id | string | 必填 | — | 固定 mix |
| source_platform | integer | 可选 | 0 | 0 / 1；与资源提供方给出的 source_platform 一致 |
| category_id | string | 可选 |  | 资源分类 ID |
| name | string | 可选 |  | 资源描述名称 |
### 5.2.9 点 / 范围标记

所属路径：Clip.markers[]。下表字段相对该对象填写。

视频支持点 / 范围标记；按素材源时间填写，减 Clip 源入点并按实际播放速度映射，同一 Clip 的微秒起点不能重复；起点、终点均须处于支持时间数值范围。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| OTIO_SCHEMA | string | 必填 | — | 固定 Marker.2 |
| marked_range | TimeRange.1 object | 必填 | — | 源时间位置；duration=0 为点，>0 为范围 |
| name | string | 可选 |  | 标记名称 |
| comment | string | 可选 |  | 标记说明；与非空 name 以换行连接 |
| color | string | 可选 | RED | PINK / RED / ORANGE / YELLOW / GREEN / CYAN / BLUE / PURPLE / MAGENTA / BLACK / WHITE |
| metadata | object | 可选 | — | 标准元数据；不定义标记业务扩展 |
视频可与同 Video 轨连续且启用的普通图片 / 视频之间设置资源转场；转场字段集中在 5.9。

## 5.3 图片素材协议

### 5.3.1 图片 · 基础定义

所属路径：MediaReference.metadata.jianying。媒体引用公共字段见 5.1；播放时间范围由 Clip.source_range 给出。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| material_id | UUID string | 关联封面 / AI 时必填 | 未指定标识 | 所属 MediaReference.metadata.jianying；同一 UUID 的声明必须一致 |
| kind | string | 可选 | Video | 额外声明使用 Video；轨道内素材放在 Video Track |
| material_type | string | 可选 | 省略 / 空 | 普通媒体不填写 video、audio、image 等不存在的枚举 |
| source | object | MissingReference 条件必填 | — | 普通图片放在 Video Track；支持包内文件、HTTPS，以及有效的即梦 / vimo 图片来源。Clip.source_range.duration 表示图片展示时长，不支持 volume、speed 或音频淡入淡出。；ExternalReference 直接填写 target_url |
普通图片放在 Video Track；支持包内文件、HTTPS，以及有效的即梦 / vimo 图片来源。Clip.source_range.duration 表示图片展示时长，不支持 volume、speed 或音频淡入淡出。

### 5.3.2 片段编辑字段

所属路径：Clip.metadata.jianying。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| version | string | 可选 | — | 三段数字 a.b.c；独立最低版本门槛只使用 Timeline 根字段 |
| clip | object | 可选 | 默认变换 | 视觉片段变换，见 5.3.3 |
| crop | object | 可选 | 无裁剪 | 普通视频 / 图片矩形裁剪，见 5.3.5 |
| corner_pin | object | 可选 | 无变形 | 普通视频 / 图片、资源 sticker 四角变形，见 5.3.6 |
| animations | object[] | 可选 | [] | 画面、文字、资源 sticker 动画，见 5.3.7 |
| mix_mode | 样式资源 object | 可选 | 无指定混合模式 | 普通视频 / 图片混合模式，panel_id=mix；见 5.3.8 |
| keyframes | object | 可选 | 不添加关键帧 | 位移 X/Y、缩放 X/Y、旋转；字段与约束见 5.2.2 的关键帧说明 |
### 5.3.3 位置 / 缩放 / 旋转 / 翻转

所属路径：Clip.metadata.jianying.clip。下表字段相对该对象填写。

图片支持本表视觉变换；坐标为画布归一化坐标。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| transform | object | 可选 | 默认位置 | 画布位置，见 5.3.4 |
| scale | object | 可选 | 原始大小 | 双轴正倍率，见 5.3.4 |
| rotation | number | 可选 | 0 | 有限数值，单位度 |
| flip | object | 可选 | 不翻转 | 水平 / 垂直翻转，见 5.3.4 |
### 5.3.4 变换嵌套字段

所属路径：Clip.metadata.jianying.clip。下表字段相对该对象填写。

transform 使用画布归一化坐标，不使用像素；与 crop、corner_pin 的素材坐标分别定义。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| transform.x | number | 可选 | 0 | 有限数值；画布中心原点，X 向右 |
| transform.y | number | 可选 | 0 | 有限数值；画布中心原点，Y 向上 |
| scale.x | number | 可选 | 1 | 有限正数；水平缩放 |
| scale.y | number | 可选 | 1 | 有限正数；垂直缩放 |
| flip.horizontal | boolean | 可选 | false | 水平翻转 |
| flip.vertical | boolean | 可选 | false | 垂直翻转 |
### 5.3.5 矩形裁剪

所属路径：Clip.metadata.jianying.crop。下表字段相对该对象填写。

图片支持自由矩形裁剪；四个边界均必填，原点为素材左上角。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| left | number | 必填 | — | 有限值 0～1；必须小于 right |
| top | number | 必填 | — | 有限值 0～1；必须小于 bottom |
| right | number | 必填 | — | 有限值 0～1；必须大于 left |
| bottom | number | 必填 | — | 有限值 0～1；必须大于 top |
### 5.3.6 四角变形

所属路径：Clip.metadata.jianying.corner_pin。下表字段相对该对象填写。

图片支持静态四角坐标；素材中心为原点，X 向右、Y 向下，未指定点使用矩形默认值。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| enabled | boolean | 可选 | true | false 保留所填坐标并关闭变形 |
| upper_left | object | 可选 | (-1,-1) | 左上角；出现时 x / y 均必填 |
| upper_right | object | 可选 | (1,-1) | 右上角；出现时 x / y 均必填 |
| lower_left | object | 可选 | (-1,1) | 左下角；出现时 x / y 均必填 |
| lower_right | object | 可选 | (1,1) | 右下角；出现时 x / y 均必填 |
| upper_left.x | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| upper_left.y | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| upper_right.x | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| upper_right.y | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| lower_left.x | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| lower_left.y | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| lower_right.x | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| lower_right.y | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
### 5.3.7 入场 / 出场 / 组合动画

所属路径：Clip.metadata.jianying.animations[]。下表字段相对该对象填写。

图片动画 type 为 in / out / group，panel_id=video；同一 type 最多一项，三段总时长不超过实际播放时长。in 从起点开始，out 从终点倒推，group 从 in 结束后开始。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| type | string | 必填 | — | in / out / group；同类最多一项 |
| duration_us | integer | 必填 | — | 正整数微秒；不超过有效播放时长及 9007199254740991 |
| resource | 样式资源 object | 必填 | — | 真实动画资源，字段见 5.1.8 |
### 5.3.8 资源混合模式

所属路径：Clip.metadata.jianying.mix_mode。下表字段相对该对象填写。

仅普通视频 / 图片支持；这是资源对象，不接受 multiply 等单一模式字符串。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| resource_id | string | 必填 | — | 真实混合模式资源 ID |
| effect_id | string | 必填 | — | 真实 Effect ID；不得假定等于 resource_id |
| panel_id | string | 必填 | — | 固定 mix |
| source_platform | integer | 可选 | 0 | 0 / 1；与资源提供方给出的 source_platform 一致 |
| category_id | string | 可选 |  | 资源分类 ID |
| name | string | 可选 |  | 资源描述名称 |
### 5.3.9 点 / 范围标记

所属路径：Clip.markers[]。下表字段相对该对象填写。

图片支持点 / 范围标记；按素材源时间填写，减 Clip 源入点并按实际播放速度映射，同一 Clip 的微秒起点不能重复；起点、终点均须处于支持时间数值范围。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| OTIO_SCHEMA | string | 必填 | — | 固定 Marker.2 |
| marked_range | TimeRange.1 object | 必填 | — | 源时间位置；duration=0 为点，>0 为范围 |
| name | string | 可选 |  | 标记名称 |
| comment | string | 可选 |  | 标记说明；与非空 name 以换行连接 |
| color | string | 可选 | RED | PINK / RED / ORANGE / YELLOW / GREEN / CYAN / BLUE / PURPLE / MAGENTA / BLACK / WHITE |
| metadata | object | 可选 | — | 标准元数据；不定义标记业务扩展 |
图片可与同 Video 轨连续且启用的普通图片 / 视频之间设置资源转场；转场字段集中在 5.9。

## 5.4 音频素材协议

### 5.4.1 音频 · 基础定义

所属路径：MediaReference.metadata.jianying。媒体引用公共字段见 5.1；播放时间范围由 Clip.source_range 给出。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| material_id | UUID string | 关联封面 / AI 时必填 | 未指定标识 | 所属 MediaReference.metadata.jianying；同一 UUID 的声明必须一致 |
| kind | string | 可选 | Audio | 额外声明使用 Audio；轨道内素材放在 Audio Track |
| material_type | string | 可选 | 省略 / 空 | 普通媒体不填写 video、audio、image 等不存在的枚举 |
| source | object | MissingReference 条件必填 | — | 音频使用 Audio Track；支持包内文件、HTTPS，平台来源需支持对应音频类型并具有访问权限。；ExternalReference 直接填写 target_url |
音频使用 Audio Track；支持包内文件、HTTPS，平台来源需支持对应音频类型并具有访问权限。

### 5.4.2 音量 / 固定变速 / 淡入淡出

所属路径：Clip.metadata.jianying。下表字段相对该对象填写。

Audio Clip 不支持视觉变换、裁剪、四角变形、画面动画或混合模式。source_range 为变速前截取长度；fade_* 使用微秒并作用于实际播放片段。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| version | string | 可选 | — | 三段数字 a.b.c；独立最低版本门槛只使用 Timeline 根字段 |
| volume | number | 可选 | 1 | 视频 / 音频；有限非负音量倍率，1 为原音量（0 dB），0 为静音 |
| speed | number | 可选 | 1 | 视频 / 音频；有限倍率 0.1～100，不含曲线变速 |
| fade_in_us | integer | 可选 | 无淡入 | 仅音频；0～9007199254740991 微秒，超过播放时长时取有效播放时长 |
| fade_out_us | integer | 可选 | 无淡出 | 仅音频；同上 |
| keyframes.volume | object[] | 可选 | 不添加音量关键帧 | 仅独立 Audio Clip；非空数组，每点仅含 time_us 与 value，线性插值 |
| keyframes.volume[].time_us | integer | 必填 | — | 片段播放起点的相对微秒；0～9007199254740991；严格递增且小于变速后的实际播放时长 |
| keyframes.volume[].value | number | 必填 | — | 有限非负音量倍率；1 为原音量，0 为静音；不支持视频原声音量关键帧 |
### 5.4.3 点 / 范围标记

所属路径：Clip.markers[]。下表字段相对该对象填写。

音频支持标记；起点按素材源时间填写，减 Clip 源入点并按速度映射，不能填成轨道绝对位置；同一 Clip 微秒起点不得重复，起点与终点须处于支持时间数值范围。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| OTIO_SCHEMA | string | 必填 | — | 固定 Marker.2 |
| marked_range | TimeRange.1 object | 必填 | — | 源时间位置；duration=0 为点，>0 为范围 |
| name | string | 可选 |  | 标记名称 |
| comment | string | 可选 |  | 标记说明；与非空 name 以换行连接 |
| color | string | 可选 | RED | PINK / RED / ORANGE / YELLOW / GREEN / CYAN / BLUE / PURPLE / MAGENTA / BLACK / WHITE |
| metadata | object | 可选 | — | 标准元数据；不定义标记业务扩展 |
## 5.5 文字素材协议

### 5.5.1 正文 / 字体 / 排版

所属路径：MissingReference.metadata.jianying（包含 text）。下表字段相对该对象填写。

文字使用 Video 轨道；无需 target_url / source。时长由 Clip.source_range 描述，画布位置、缩放、旋转、翻转与动画放在 Clip.metadata.jianying。

使用 text_template 时，媒体引用扩展仅允许 version、material_id、kind、text、text_template；不能同时覆盖 font、font_size、text_color、bubble、flower 等其他文字样式。片段可设置整体位置、缩放、旋转及其关键帧；不支持外层 clip.flip 或 animations，模板内部样式与动画沿用资源定义。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| text | string | 必填 | — | 可编辑正文，允许换行；不支持富文本分段 |
| font | 样式资源 object | 可选 | 默认字体 | panel_id=fonts；字段见 5.1.8 |
| font_size | number | 可选 | 8 | 有限正值；字号单位 pt，独立于 Clip.scale |
| text_color | string | 可选 | #FFFFFF | #RRGGBB，不含 Alpha |
| alignment | string | 可选 | center | left / center / right；竖排时对应上 / 中 / 下 |
| typesetting | integer | 可选 | 0 | 0 横排；1 竖排 |
| bold_width | number | 可选 | 0 | -0.05～0.05；相对行高的粗细比例，常用粗体 0.008 |
| italic_degree | integer | 可选 | 0 | 0～45 度；常用斜体 10 |
| has_underline | boolean | 可选 | false | 是否启用下划线 |
| underline_width | number | 可选 | 0.05 | 0～1，相对行高比例 |
| underline_offset | number | 可选 | 0.22 | 0～1，相对行高比例 |
| letter_spacing | number | 可选 | 0 | -0.5～5；间距比例，面板值换算时除以 20 |
| line_spacing | number | 可选 | 0.02 | -0.5～5；间距比例，面板值换算时除以 20 |
| opacity | number | 可选 | 1 | 0～1；整体不透明度，同时作用于文字和背景 |
| background | object | 可选 | 不启用 | 背景，见 5.5.2 |
| border | object | 可选 | 不启用 | 描边，见 5.5.3 |
| shadow | object | 可选 | 不启用 | 阴影，见 5.5.4 |
| curve | object | 可选 | 不启用 | 弯曲，见 5.5.5 |
| glow | object | 可选 | 不启用 | 资源发光，见 5.5.6 |
| bubble | 样式资源 object | 可选 | 无气泡 | panel_id=bubble；按 5.1.8 填真实资源；可与 flower 同时填写；气泡按客户端行为关闭文字弯曲 |
| flower | 样式资源 object | 可选 | 无花字 | panel_id=flower；按 5.1.8 填真实资源，使用资源自带样式参数 |
| text_template | 样式资源 object | 可选 | 普通文字 | 按 5.1.8 填模板的真实 resource_id、effect_id、panel_id 和来源平台；下载模板及依赖，text 替换第一个可编辑文字项，其余文字、样式和动画沿用模板 |
### 5.5.2 文字背景

所属路径：MissingReference.metadata.jianying.background。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| enabled | boolean | 可选 | true | false 关闭；对象省略则不启用 |
| color | string | 条件必填 | — | #RRGGBB；enabled=true 时必填 |
| opacity | number | 可选 | 1 | 0～1，背景不透明度 |
| style | string | 可选 | square | square 整体矩形 / wrap 贴合文字 / wrap_line 逐行 |
| round_radius | number | 可选 | 0 | 0～1，圆角比例 |
| width | number | 可选 | 0.14 | 0～1，背景宽度比例，非像素 |
| height | number | 可选 | 0.14 | 0～1，背景高度比例，非像素 |
| horizontal_offset | number | 可选 | 0 | -1～1，水平偏移比例 |
| vertical_offset | number | 可选 | 0 | -1～1，垂直偏移比例 |
### 5.5.3 文字描边

所属路径：MissingReference.metadata.jianying.border。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| enabled | boolean | 可选 | true | false 关闭；对象省略则不启用 |
| color | string | 条件必填 | — | #RRGGBB；启用时必填 |
| opacity | number | 可选 | 1 | 0～1，不透明度 |
| width | number | 可选 | 0.08 | 0～1，描边宽度比例 |
| mode | string | 可选 | outer | outer 外描边 / inner 内描边 / center 居中 |
### 5.5.4 文字阴影

所属路径：MissingReference.metadata.jianying.shadow。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| enabled | boolean | 可选 | true | false 关闭；对象省略则不启用 |
| color | string | 条件必填 | — | #RRGGBB；启用时必填 |
| opacity | number | 可选 | 0.9 | 0～1，不透明度 |
| angle | number | 可选 | -45 | -9999～9999，单位度 |
| smoothing | number | 可选 | 0.45 | 0～3，柔化参数 |
| distance | number | 可选 | 5 | 0～100，距离参数；非面板百分比 |
### 5.5.5 文字弯曲

所属路径：MissingReference.metadata.jianying.curve。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| enabled | boolean | 可选 | true | false 关闭；对象省略则不启用 |
| angle | number | 可选 | 72 | -9999～9999 度；正负决定弯曲方向 |
### 5.5.6 文字发光

所属路径：MissingReference.metadata.jianying.glow。下表字段相对该对象填写。

资源的调色、方向和参数能力以对应道具为准；建议显式填写该资源适用值。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| enabled | boolean | 可选 | true | false 关闭；对象省略则不启用 |
| resource | 样式资源 object | 条件必填 | — | 启用时必填，panel_id=text_glow；见 5.1.8 |
| color | string | 可选 | 已启用描边颜色，否则正文颜色 | #RRGGBB；资源须支持自定义颜色 |
| strength | number | 可选 | 0.2 | 0～1，发光强度 |
| range | number | 可选 | 0.3 | 0～1，发光范围 |
| dir_x | number | 可选 | 0.5 | 0～1，水平调节参数 |
| dir_y | number | 可选 | 0.5 | 0～1，垂直调节参数 |
### 5.5.7 文字片段编辑字段

所属路径：Clip.metadata.jianying。下表字段相对该对象填写。

文字使用 MissingReference.1 和 Video Track；时长由 Clip.source_range 指定，不支持音量、变速、裁剪、四角变形或 markers。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| version | string | 可选 | — | 三段数字 a.b.c；独立最低版本门槛只使用 Timeline 根字段 |
| clip | object | 可选 | 默认变换 | 视觉片段变换，见 5.5.8 |
| animations | object[] | 可选 | [] | 画面、文字、资源 sticker 动画，见 5.5.10 |
| keyframes | object | 可选 | 不添加关键帧 | 位移 X/Y、缩放 X/Y、旋转；字段与约束见 5.2.2 的关键帧说明 |
### 5.5.8 文字位置 / 大小 / 旋转 / 翻转

所属路径：Clip.metadata.jianying.clip。下表字段相对该对象填写。

字号为文字素材属性，片段缩放独立；位置为画布中心归一化坐标。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| transform | object | 可选 | 默认位置 | 画布位置，见 5.5.9 |
| scale | object | 可选 | 原始大小 | 双轴正倍率，见 5.5.9 |
| rotation | number | 可选 | 0 | 有限数值，单位度 |
| flip | object | 可选 | 不翻转 | 水平 / 垂直翻转，见 5.5.9 |
### 5.5.9 文字变换嵌套字段

所属路径：Clip.metadata.jianying.clip。下表字段相对该对象填写。

transform 使用画布归一化坐标，不使用像素；与 crop、corner_pin 的素材坐标分别定义。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| transform.x | number | 可选 | 0 | 有限数值；画布中心原点，X 向右 |
| transform.y | number | 可选 | -0.8 | 有限数值；画布中心原点，Y 向上 |
| scale.x | number | 可选 | 1 | 有限正数；水平缩放 |
| scale.y | number | 可选 | 1 | 有限正数；垂直缩放 |
| flip.horizontal | boolean | 可选 | false | 水平翻转 |
| flip.vertical | boolean | 可选 | false | 垂直翻转 |
### 5.5.10 文字入场 / 出场 / 循环动画

所属路径：Clip.metadata.jianying.animations[]。下表字段相对该对象填写。

文字动画 type=in / out / loop，panel_id=text；同类最多一项，in+out 不超过文字片段时长。loop 的 duration_us 表示循环周期。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| type | string | 必填 | — | in / out / loop；同类最多一项 |
| duration_us | integer | 必填 | — | 正整数微秒；不超过有效播放时长及 9007199254740991 |
| resource | 样式资源 object | 必填 | — | 真实动画资源，字段见 5.1.8 |
## 5.6 贴纸素材协议

### 5.6.1 贴纸类型与素材字段

所属路径：MediaReference.metadata.jianying。资源 sticker 放在 Video Track。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| material_type | string | 必填 | — | 固定 sticker，表示资源贴纸 |
| kind | string | 可选 | Video | 额外声明使用 Video；轨道使用 Video |
| resource | object | sticker 必填 | — | 资源贴纸使用 MissingReference 与真实资源描述 |
### 5.6.2 资源贴纸字段

所属路径：MissingReference.metadata.jianying.resource（material_type=sticker）。下表字段相对该对象填写。

本表用于 material_type=sticker。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| resource_id | string | 必填 | — | 真实非空资源 ID |
| effect_id | string | 必填 | — | 真实非空 Effect ID；需与资源匹配 |
| panel_id | string | 条件必填 | 未指定 | 真实资源面板；来源类型 0 的资源无法直接复用时必填 |
| source_platform | integer | 可选 | 0 | 0 / 1；与资源提供方给出的 source_platform 一致 |
| category_id | string | 可选 |  | 资源分类 ID |
| value | number | 可选 | 1 | 0～1，资源作用强度 |
| adjust_params | object[] | 可选 | [] | 道具调节参数项，见 5.6.8 |
### 5.6.3 贴纸片段编辑字段

所属路径：Clip.metadata.jianying。下表字段相对该对象填写。

当前 PC 的资源 sticker 支持视觉变换、位移 / 缩放 / 旋转关键帧、贴纸动画与 corner_pin。资源贴纸不支持音量、变速、淡入淡出、crop、mix_mode 或 markers。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| version | string | 可选 | — | 三段数字 a.b.c；独立最低版本门槛只使用 Timeline 根字段 |
| clip | object | 可选 | 默认变换 | 视觉片段变换，见 5.6.4 |
| corner_pin | object | 可选 | 无变形 | 普通视频 / 图片、资源 sticker 四角变形，见 5.6.6 |
| animations | object[] | 可选 | [] | 画面、文字、资源 sticker 动画，见 5.6.7 |
| keyframes | object | 可选 | 不添加关键帧 | 位移 X/Y、缩放 X/Y、旋转；字段与约束见 5.2.2 的关键帧说明 |
### 5.6.4 贴纸位置 / 大小 / 旋转 / 翻转

所属路径：Clip.metadata.jianying.clip。下表字段相对该对象填写。

资源贴纸支持本表视觉变换。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| transform | object | 可选 | 默认位置 | 画布位置，见 5.6.5 |
| scale | object | 可选 | 原始大小 | 双轴正倍率，见 5.6.5 |
| rotation | number | 可选 | 0 | 有限数值，单位度 |
| flip | object | 可选 | 不翻转 | 水平 / 垂直翻转，见 5.6.5 |
### 5.6.5 贴纸变换嵌套字段

所属路径：Clip.metadata.jianying.clip。下表字段相对该对象填写。

transform 使用画布归一化坐标，不使用像素；与 crop、corner_pin 的素材坐标分别定义。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| transform.x | number | 可选 | 0 | 有限数值；画布中心原点，X 向右 |
| transform.y | number | 可选 | 0 | 有限数值；画布中心原点，Y 向上 |
| scale.x | number | 可选 | 1 | 有限正数；水平缩放 |
| scale.y | number | 可选 | 1 | 有限正数；垂直缩放 |
| flip.horizontal | boolean | 可选 | false | 水平翻转 |
| flip.vertical | boolean | 可选 | false | 垂直翻转 |
### 5.6.6 资源贴纸四角变形

所属路径：Clip.metadata.jianying.corner_pin。下表字段相对该对象填写。

资源 sticker 支持四角变形。素材中心原点，X 向右、Y 向下，允许边界外坐标。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| enabled | boolean | 可选 | true | false 保留所填坐标并关闭变形 |
| upper_left | object | 可选 | (-1,-1) | 左上角；出现时 x / y 均必填 |
| upper_right | object | 可选 | (1,-1) | 右上角；出现时 x / y 均必填 |
| lower_left | object | 可选 | (-1,1) | 左下角；出现时 x / y 均必填 |
| lower_right | object | 可选 | (1,1) | 右下角；出现时 x / y 均必填 |
| upper_left.x | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| upper_left.y | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| upper_right.x | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| upper_right.y | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| lower_left.x | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| lower_left.y | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| lower_right.x | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
| lower_right.y | number | 条件必填 | — | 有限数值，允许超出 [-1,1] |
### 5.6.7 贴纸入场 / 出场 / 循环动画

所属路径：Clip.metadata.jianying.animations[]。下表字段相对该对象填写。

资源贴纸使用 type=in / out / loop、panel_id=sticker；同类最多一项，in+out 不超过片段时长。loop 的 duration_us 是循环周期。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| type | string | 必填 | — | in / out / loop；同类最多一项 |
| duration_us | integer | 必填 | — | 正整数微秒；不超过有效播放时长及 9007199254740991 |
| resource | 样式资源 object | 必填 | — | 真实动画资源，字段见 5.1.8 |
### 5.6.8 资源贴纸调节项

所属路径：MissingReference.metadata.jianying.resource.adjust_params[]。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| name | string | 必填 | — | 非空参数名，须属于该道具 |
| value | number | 必填 | — | 有限数值，当前参数值；按道具范围填写 |
| default_value | number | 必填 | — | 有限数值，参数默认值 |
## 5.7 特效素材协议

### 5.7.1 全局特效 · 基础定义

所属路径：MediaReference.metadata.jianying。媒体引用公共字段见 5.1；播放时间范围由 Clip.source_range 给出。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| material_id | UUID string | 关联封面 / AI 时必填 | 未指定标识 | 所属 MediaReference.metadata.jianying；同一 UUID 的声明必须一致 |
| kind | string | 可选 | Video | 额外声明使用 Video；轨道内素材放在 Video Track |
| material_type | string | 必填 | — | effect |
| resource | object | 必填 | — | 真实资源描述；字段见本类型后续小节 |
全局特效通过 Video Track 的 Clip 描述作用时间；不支持源入点裁剪、视觉变换、音量、变速、动画、淡入淡出或 markers。

### 5.7.2 特效资源字段

所属路径：MissingReference.metadata.jianying.resource（material_type=effect）。下表字段相对该对象填写。

资源须真实、可访问且适用于目标平台；无需在包内提供资源目录。source / target_url 不用于填写剪映效果资源的文件路径。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| resource_id | string | 必填 | — | 真实非空资源 ID |
| effect_id | string | 必填 | — | 真实非空 Effect ID；需与资源匹配 |
| panel_id | string | 条件必填 | 未指定 | 真实资源面板；来源类型 0 的资源无法直接复用时必填 |
| source_platform | integer | 可选 | 0 | 0 / 1；与资源提供方给出的 source_platform 一致 |
| category_id | string | 可选 |  | 资源分类 ID |
| value | number | 可选 | 1 | 0～1，资源作用强度 |
| adjust_params | object[] | 可选 | [] | 道具调节参数项，见 5.7.3 |
### 5.7.3 特效调节项

所属路径：MissingReference.metadata.jianying.resource.adjust_params[]。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| name | string | 必填 | — | 非空参数名，须属于该道具 |
| value | number | 必填 | — | 有限数值，当前参数值；按道具范围填写 |
| default_value | number | 必填 | — | 有限数值，参数默认值 |
## 5.8 滤镜素材协议

### 5.8.1 全局滤镜 · 基础定义

所属路径：MediaReference.metadata.jianying。媒体引用公共字段见 5.1；播放时间范围由 Clip.source_range 给出。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| material_id | UUID string | 关联封面 / AI 时必填 | 未指定标识 | 所属 MediaReference.metadata.jianying；同一 UUID 的声明必须一致 |
| kind | string | 可选 | Video | 额外声明使用 Video；轨道内素材放在 Video Track |
| material_type | string | 必填 | — | filter |
| resource | object | 必填 | — | 真实资源描述；字段见本类型后续小节 |
全局滤镜通过 Video Track 的 Clip 描述作用时间；不支持源入点裁剪、视觉变换、音量、变速、动画、淡入淡出或 markers。

### 5.8.2 滤镜资源字段

所属路径：MissingReference.metadata.jianying.resource（material_type=filter）。下表字段相对该对象填写。

资源须真实、可访问且适用于目标平台；无需在包内提供资源目录。source / target_url 不用于填写剪映效果资源的文件路径。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| resource_id | string | 必填 | — | 真实非空资源 ID |
| effect_id | string | 必填 | — | 真实非空 Effect ID；需与资源匹配 |
| panel_id | string | 条件必填 | 未指定 | 真实资源面板；来源类型 0 的资源无法直接复用时必填 |
| source_platform | integer | 可选 | 0 | 0 / 1；与资源提供方给出的 source_platform 一致 |
| category_id | string | 可选 |  | 资源分类 ID |
| value | number | 可选 | 1 | 0～1，资源作用强度 |
| adjust_params | object[] | 可选 | [] | 道具调节参数项，见 5.8.3 |
### 5.8.3 滤镜调节项

所属路径：MissingReference.metadata.jianying.resource.adjust_params[]。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| name | string | 必填 | — | 非空参数名，须属于该道具 |
| value | number | 必填 | — | 有限数值，当前参数值；按道具范围填写 |
| default_value | number | 必填 | — | 有限数值，参数默认值 |
## 5.9 转场协议

### 5.9.1 Transition.1 · 相邻画面转场

所属路径：Video Track.children[]。下表字段相对该对象填写。

children 按 Clip A → Transition → Clip B 排列，两侧为同一 Video 轨连续且启用的普通图片 / 视频。不可跨 Gap、轨道或相邻转场。总时长=in_offset+out_offset，不推进游标；总时长≤任一邻片段实际时长的一半。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| OTIO_SCHEMA | string | 必填 | — | 固定 Transition.1 |
| transition_type | string | 必填 | — | 非空 OTIO 类型字符串，例如 Custom_Transition；道具由 resource 指定 |
| in_offset | RationalTime.1 object | 必填 | — | 必须为正并等于 out_offset |
| out_offset | RationalTime.1 object | 必填 | — | 必须为正并等于 in_offset |
| name | string | 可选 |  | 标准转场说明 |
| enabled | boolean | 可选 | true | false 跳过转场 |
| metadata | object | 必填 | — | 扩展容器 |
| metadata.jianying | object | 必填 | — | 转场扩展，见 5.9.2 |
| source_range | TimeRange.1 object / null | 可选 | — | 不定义转场时间；转场范围只使用 in_offset / out_offset，建议省略 |
| effects | array | 可选 | [] | 仅省略或 [] |
| markers | array | 可选 | [] | 仅省略或 [] |
### 5.9.2 转场扩展字段

所属路径：Transition.metadata.jianying。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| version | string | 可选 | — | 若填，三段数字；独立版本门槛只使用 Timeline 根字段 |
| material_id | UUID string | 可选 | 未指定标识 | 转场资源材料标识 |
| resource | 转场资源 object | 必填 | — | 字段见 5.9.3 |
### 5.9.3 转场资源字段

所属路径：Transition.metadata.jianying.resource。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| resource_id | string | 必填 | — | 真实非空资源 ID |
| effect_id | string | 必填 | — | 真实非空 Effect ID |
| panel_id | string | 条件必填 | 未指定 | 实际转场资源面板；通常 transition；来源类型 0 的资源无法直接复用时必填 |
| source_platform | integer | 可选 | 0 | 0 / 1；与资源提供方给出的 source_platform 一致 |
| category_id | string | 可选 |  | 资源分类 ID |
# AI 生成信息协议（extra/aigc_info.json）

## 6.1 AI 附加文件根对象

所属路径：extra/aigc_info.json。下表字段相对该对象填写。

本文件记录已经生成的图片、视频或音频及其参数，不是生成请求。产物仍须作为真实媒体在 content.otio 中声明；提示词不能替代媒体。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| version | integer | 必填 | — | 固定 2；本结构不兼容旧版 AI 文件 |
| aigc_generate_list | object[] | 必填 | — | 已有产物的生成上下文记录；允许 [] |
## 6.2 aigc_generate_list[] · 生成记录

所属路径：extra/aigc_info.json.aigc_generate_list[]。下表字段相对该对象填写。

同一输出同时具有包内 AI 记录与平台素材生成信息时，以包内记录为准。导入仅关联已生成媒体及记录，不发起 AI 生成；展示或复用仍取决于目标模型对这些参数的支持。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| material_id | UUID string | 必填 | — | 对应已声明的输出图片 / 视频 / 音频；同一输出不能重复记录 |
| prompt | string | 可选 |  | 原始生成提示词 |
| model | string | 可选 | — | 模型标识；若提供，优先于 model_params.model |
| duration | integer | 可选 | — | 正整数毫秒，例如 5000 表示 5 秒；不采用 value/rate |
| resolution | string | 可选 | — | 生成分辨率标识，取值由所选模型定义 |
| model_params | object | 可选 | {} | 模型参数对象；公共补充字段见 6.4～6.9 |
| references | object[] | 可选 | [] | 按输入顺序引用已声明素材；见 6.3 |
## 6.3 references[] · AI 参考素材

所属路径：aigc_generate_list[].references[]。下表字段相对该对象填写。

引用顺序用于首帧 / 尾帧等输入表达。本协议仅定义 references[].material_id；其他模型专属字段需由素材提供方给出，不能据此推断通用生成接口。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| material_id | UUID string | 必填 | — | 对应 content.otio 已声明素材；不落轨的引用可放在 Timeline.metadata.jianying.media_references |
## 6.4 视频 model_params · 根字段

所属路径：视频生成记录.model_params。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| model | string | 可选 | — | 模型标识；生成记录顶层 model 优先 |
| generate_video_config_list | object[] | 可选 | 一个配置对象 | 各项必须为对象；第 1 项公共字段见 6.5；后续项依模型合同 |
| method | integer | 可选 | — | 0 多模态 / 1 图生视频 / 2 首尾帧；第 1 项 method 缺省时的回退 |
| resolution | string | 可选 | — | 第 1 项 resolution 的回退；根缺省且配置有值时取配置值 |
| video_aspect_ratio | string | 可选 | — | 第 1 项同名字段的回退 |
| video_aspect_ratio_id | string | 可选 | — | 第 1 项同名字段的回退 |
| generate_video_node_type | integer | 可选 | — | 第 1 项同名字段的回退 |
| lens_motion_type | string | 可选 | — | 第 1 项同名字段的回退 |
| lens_motion_type_v1 | string | 可选 | — | 第 1 项同名字段的回退 |
| motion_speed | string | 可选 | — | 第 1 项同名字段的回退 |
| ending_control | string | 可选 | — | 第 1 项同名字段的回退；应填字符串 |
| enable_generate_audio | boolean | 可选 | — | 第 1 项同名字段的回退 |
| enable_network_search | boolean | 可选 | — | 第 1 项同名字段的回退 |
| ratio | string | 可选 | — | 配置无 video_aspect_ratio 且根同名值未提供时的回退 |
| ratio_title | string | 可选 | — | 省略时取第 1 项非空 video_aspect_ratio |
| prompt_image_uris | string[] | 可选 | — | method=1 / 2 时，缺省取首帧 / 尾帧 image_uri；已有值保留 |
| source_context | object | 可选 | — | 模型来源上下文，见 6.9 |
| contents | object[] | 可选 | — | 视频来源上下文关联引用组，见 6.9 |
## 6.5 视频配置 · 第 1 项

所属路径：model_params.generate_video_config_list[0]。下表字段相对该对象填写。

配置已有值优先。未明确 method 时，无视频 / 音频引用且有 1 张图为 1，2 张图为 2；包含时序媒体、没有首帧或超过 2 张图时为 0。模型私有枚举与参数合法性由所选模型合同定义。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| method | integer | 可选 | 按来源 / 引用组合 | 0 / 1 / 2；先取 model_params.method，再按参考素材组合推断 |
| prompt | string | 可选 | 记录 prompt | 缺省取生成记录 prompt；不从 model_params 根 prompt 回退 |
| duration_ms | integer | 可选 | 记录 / 产物时长 | 毫秒；缺省取记录 duration，再取产物时长 |
| resolution | string | 可选 | — | 配置已有值 → 记录 resolution → model_params.resolution |
| video_aspect_ratio | string | 可选 | — | 缺省取根同名字段，再取根 ratio；不受画布 ratio 枚举限制 |
| video_aspect_ratio_id | string | 可选 | 16:9→rate169；9:16→rate916；1:1→ratesqure | 根同名字段回退；可由已知比例映射 |
| generate_video_node_type | integer | 可选 | 1 | 根同名字段回退 |
| lens_motion_type | string | 可选 | Still | 根同名字段回退 |
| lens_motion_type_v1 | string | 可选 | auto | 根同名字段回退 |
| motion_speed | string | 可选 | Moderate | 根同名字段回退 |
| ending_control | string | 可选 | 字符串 1.0 | 根同名字段回退 |
| enable_generate_audio | boolean | 可选 | false | 根同名字段回退 |
| enable_network_search | boolean | 可选 | false | 根同名字段回退 |
| first_frame_image | object | 可选 | 第一张参考图片 | method=1 / 2 时，省略则取第一张参考图片；见 6.6 |
| end_frame_image | object | 可选 | 第二张参考图片 | method=2 时，省略则取第二张参考图片；见 6.6 |
## 6.6 首帧 / 尾帧图片对象

所属路径：generate_video_config_list[0].first_frame_image 或 end_frame_image。下表字段相对该对象填写。

两个字段使用相同对象结构。通过 references.material_id 关联时可省略帧图片对象；不应填写不存在的 URI。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| image_uri | string | 条件必填 | — | 真实图片路径；通过参考素材关联时表示该参考图片的本地文件路径 |
| width | integer | 可选 | — | 图片实际像素宽度；按真实素材填写 |
| height | integer | 可选 | — | 图片实际像素高度；按真实素材填写 |
## 6.7 图片 model_params

所属路径：图片生成记录.model_params。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| model | string | 可选 | — | 模型标识；记录顶层 model 优先 |
| ability_list | object[] | 可选 | 有图片引用时 general_reference，否则 [] | 图片能力项，见下表；缺省且有图片参考时使用 general_reference |
| prompt_image_uris | string[] | 可选 | [] | 模型图片输入字段；已有值保留 |
| resolution | string | 可选 | — | 缺省时取记录 resolution |
| source_context | object | 可选 | — | 模型来源上下文；对象成员不属于本协议的通用字段，普通 OTIOZ 工程可省略 |
## 6.8 ability_list[] · 图片能力项

所属路径：图片记录.model_params.ability_list[]。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| name | string | 可选 | — | 已知公共能力 general_reference；其他值按模型合同 |
| image_uri_list | string[] | 可选 | 关联的参考图片路径 | general_reference 且缺省时取引用图片本地路径；已有值保留 |
## 6.9 来源上下文与引用组

所属路径：model_params。下表字段相对该对象填写。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| source_context.dreamina_aigc_flow | 模型对象 | 可选 / 透传 | — | 即梦来源上下文；对象成员由素材提供方定义，普通 OTIOZ 工程可省略 |
| source_context.dreamina_input | 模型对象 | 可选 / 透传 | — | 来源模型输入；对象成员由素材提供方定义，普通 OTIOZ 工程可省略 |
| contents | object[] | 可选 / 透传 | — | 已有值保留；视频且存在 dreamina_aigc_flow 时，缺省表示参考视频 / 音频 VID 组 |
| contents[].name | string | 可选 | user_video | 按缺省引用组表达时固定 user_video |
| contents[].type | string | 可选 | video_vid_list | 按缺省引用组表达时固定 video_vid_list |
| contents[].video_vid_list | string[] | 可选 | 引用 VID 列表 | 缺省引用组中先视频 VID、后音频 VID |
## 6.10 音频参数与开放字段边界

| 字段（相对生成记录） | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| model_params.audio_generate_type | string | 朗读记录必填 | 音乐记录 | reading 表示 AI 朗读 |
| model_params.references | object[] | 可选 | 无参考项 | 朗读参考素材或音色项；模型专属字段按模型合同保留 |
| model_params.references[].material_id | UUID string | 关联包内素材时必填 | — | 引用已声明并准备就绪的音频 / 视频 / 图片；仅作参考时可在 Timeline.metadata.jianying.media_references 声明，无需落轨 |
| model_params.references[].type / reading_reference_type | string | 可选 | 按实际素材类型 | 任一为 voice 时按音色参考保留其专属字段；普通素材参考由导入器填实际 type 与 file_path |
| model_params.references[].title / duration_us | string / integer | 可选 | 素材名 / 实际时长 | 缺少 title 时补素材名；未提供 duration_us、duration_ms、duration 时补实际 duration_us |
6.3 的顶层 references[].material_id 可用于公共参考关联，朗读导入会按 UUID 合并到 model_params.references；音色类别应在 model_params.references 内明确指定。普通素材参考的本地路径由导入器生成，调用方无需提供客户端绝对路径；音色项保留模型专属参数。

音频生成记录沿用 6.2 的公共字段。model_params.audio_generate_type=reading 时按 AI 朗读记录还原；其他值或省略时按音乐记录处理。朗读参考素材字段见下表；其他 model_params.* 与模型来源对象成员按所选模型合同表达，不等于 V1.0.0 支持任意模型功能。导入只还原已有产物和生成信息，不发起生成。

# 账号条件协议（extra/account.json）

## 7.1 平台账号条件

所属路径：extra/account.json。下表字段相对该对象填写。

仅一组对象，不支持账号数组或多条件列表。jianying 为当前登录 UID；dreamina / pippit 为对应绑定平台 UID。账号条件不替代素材访问权限，不定义自动登录、账号切换或绑定操作。

| 字段 | 类型 | 必填性 | 默认值 | 含义与约束 |
|---|---|---|---|---|
| platform | string | 必填 | — | 非空：jianying 剪映 / dreamina 即梦 / pippit 小云雀 |
| uid | string | 必填 | — | 非空平台 UID；首尾空白去除后匹配，不能用数字代替 |
| extra | object | 可选 | {} | 附加元数据；不参与 UID 匹配，不定义成员业务效果 |
# 完整协议示例

## 8.1 content.otio

以下完整 content.otio 示例包含视频片段和仅用于 AI 参考的图片声明。视频文件须至少 5 秒，reference.png 为真实图片；路径与 UUID 按实际包一致填写。普通视频导入可省略 media_references 中的参考图片声明及 extra/；首次生成工程可使用配套手册中的无依赖最小示例。

```
{
  "OTIO_SCHEMA": "Timeline.1",
  "name": "OTIOZ 示例",
  "metadata": {
    "jianying": {
      "canvas": {
        "ratio": "16:9",
        "width": 1920,
        "height": 1080
      },
      "media_references": [
        {
          "OTIO_SCHEMA": "ExternalReference.1",
          "target_url": "media/reference.png",
          "metadata": {
            "jianying": {
              "material_id": "22222222-2222-4222-8222-222222222222",
              "kind": "Video"
            }
          }
        }
      ]
    }
  },
  "tracks": {
    "OTIO_SCHEMA": "Stack.1",
    "children": [
      {
        "OTIO_SCHEMA": "Track.1",
        "kind": "Video",
        "children": [
          {
            "OTIO_SCHEMA": "Clip.1",
            "media_reference": {
              "OTIO_SCHEMA": "ExternalReference.1",
              "name": "生成视频",
              "target_url": "media/video.mp4",
              "available_range": {
                "OTIO_SCHEMA": "TimeRange.1",
                "start_time": {
                  "OTIO_SCHEMA": "RationalTime.1",
                  "value": 0,
                  "rate": 30
                },
                "duration": {
                  "OTIO_SCHEMA": "RationalTime.1",
                  "value": 150,
                  "rate": 30
                }
              },
              "metadata": {
                "jianying": {
                  "material_id": "11111111-1111-4111-8111-111111111111"
                }
              }
            },
            "source_range": {
              "OTIO_SCHEMA": "TimeRange.1",
              "start_time": {
                "OTIO_SCHEMA": "RationalTime.1",
                "value": 0,
                "rate": 30
              },
              "duration": {
                "OTIO_SCHEMA": "RationalTime.1",
                "value": 150,
                "rate": 30
              }
            },
            "metadata": {
              "jianying": {
                "volume": 1,
                "clip": {
                  "scale": {
                    "x": 1,
                    "y": 1
                  }
                }
              }
            }
          }
        ]
      }
    ]
  }
}
```

## 8.2 extra/aigc_info.json

通过相同输出 material_id 关联视频，通过 references[].material_id 关联额外图片声明；示例为图生视频上下文。

```
{
  "version": 2,
  "aigc_generate_list": [
    {
      "material_id": "11111111-1111-4111-8111-111111111111",
      "prompt": "示例提示词",
      "duration": 5000,
      "references": [
        {
          "material_id": "22222222-2222-4222-8222-222222222222"
        }
      ],
      "model_params": {
        "ratio": "16:9",
        "generate_video_config_list": [
          {
            "method": 1
          }
        ]
      }
    }
  ]
}
```

## 8.3 extra/account.json（可选）

只有交付对象需要限制平台账号时才添加 extra/account.json；普通包内媒体示例可完全省略此文件。下面的 uid 是待替换的占位值，不应原样用于可导入示例。

```
{
  "platform": "dreamina",
  "uid": "替换为实际UID",
  "extra": {}
}
```

## 8.4 编辑子协议示例 · 音频

下列对象为 Audio Clip 的 metadata 摘录；将源截取范围与真实媒体引用补入 Clip。

```
{
  "metadata": {
    "jianying": {
      "volume": 0.8,
      "speed": 2,
      "fade_in_us": 300000,
      "fade_out_us": 500000
    }
  }
}
```

## 8.5 编辑子协议示例 · 裁剪与变形

```
{
  "metadata": {
    "jianying": {
      "crop": {
        "left": 0.2,
        "top": 0.1,
        "right": 0.8,
        "bottom": 0.9
      },
      "corner_pin": {
        "upper_left": {
          "x": -0.6,
          "y": -1
        },
        "upper_right": {
          "x": 0.6,
          "y": -1
        }
      }
    }
  }
}
```

## 8.6 文字子协议示例

```
{
  "OTIO_SCHEMA": "MissingReference.1",
  "metadata": {
    "jianying": {
      "text": "标题\n可编辑文字",
      "font_size": 24,
      "text_color": "#FFD166",
      "bold_width": 0.008,
      "background": {
        "color": "#24507A",
        "round_radius": 0.3
      },
      "border": {
        "color": "#FFFFFF"
      },
      "shadow": {
        "color": "#000000"
      }
    }
  }
}
```

## 8.7 转场子协议示例

此对象放在两个同轨有效画面 Clip 之间。总转场时长 0.4 秒，两侧各需至少 0.8 秒。资源占位值须换成真实 ID。

```
{
  "OTIO_SCHEMA": "Transition.1",
  "transition_type": "Custom_Transition",
  "in_offset": {
    "OTIO_SCHEMA": "RationalTime.1",
    "value": 6,
    "rate": 30
  },
  "out_offset": {
    "OTIO_SCHEMA": "RationalTime.1",
    "value": 6,
    "rate": 30
  },
  "metadata": {
    "jianying": {
      "resource": {
        "resource_id": "替换为真实资源ID",
        "effect_id": "替换为真实Effect ID",
        "panel_id": "transition",
        "source_platform": 1
      }
    }
  }
}
```

# 字段校验与兼容约束

## 9.1 必须满足的组合约束

| 类别 | 约束 |
|---|---|
| 结构 | 根 Timeline.1；单层 Stack→Track；至少一个启用且支持的 Clip；活动引用必须存在 |
| 类型 | Video / Audio 分类与素材类型、编辑子协议适用范围一致 |
| 时间 | 有效 rate 与 duration；不超源媒体；动画 / 转场按有效播放时长约束；关键帧时间为片段内相对微秒，同一数组严格递增且小于变速后的实际播放时长 |
| 关联 | UUID 有效；同 UUID 声明一致；封面为普通图片；AI 输出 / 参考均已声明 |
| 来源 | 包内媒体文件、符合 2.2 约束的公网 HTTPS 地址或有效的平台素材 ID |
| 资源 | 真实 resource_id 与 effect_id；资源类型、面板、参数和目标平台相符 |
| 账号 | 满足最低客户端版本和可选账号条件 |
## 9.2 不支持的子集

嵌套时间线 / 轨道、图片序列、容器或轨道裁剪、曲线变速、视频原声音量关键帧和淡入淡出、基础位移 / 缩放 / 旋转及独立 Audio Clip 音量以外的关键帧、非空标准 OTIO effects、非普通媒体 Clip 标记、非对称转场偏移、富文本分段和身体特效不属于 V1.0.0 支持范围。气泡、花字和文字模板的支持字段见 5.5.1。

## 9.3 扩展与兼容规则

仅本文声明的对象、字段和组合属于支持子集。未列出的业务键没有功能保证；未定义的标准信息、元数据或模型透传字段不因此获得剪映编辑能力，也不保证再次导出保留。

metadata 作为扩展容器，不意味着任意 metadata.jianying 字段可用。可选对象一旦出现，应满足其类型和条件必填要求；除明确允许的字段外，不用 null 代替对象。各字段的默认值在所属对象存在且条件成立时适用。

# 协议结构与分类索引

## 10.1 协议对象关系

```
OTIOZ（ZIP）
├─ content.otio：Timeline.1
│  ├─ metadata.jianying：版本 / 画布 / 封面 / 额外素材
│  └─ tracks：Stack.1
│     └─ children[]：Track.1（Video / Audio）
│        └─ children[]：Clip.1 / Clip.2 / Gap.1 / Transition.1
│           ├─ Clip → MediaReference → source / text / resource
│           ├─ Clip.metadata.jianying → 编辑子协议
│           ├─ Clip.markers[] → Marker.2
│           └─ Transition.metadata.jianying → 转场资源
├─ media/：普通包内媒体
└─ extra/：aigc_info.json / account.json
```

## 10.2 编辑能力适用矩阵

| 素材类型 | 视觉变换 | 音量/变速 | 淡入淡出 | 裁剪 | 四角变形 | 动画 | 标记 | 混合/邻接转场 |
|---|---|---|---|---|---|---|---|---|
| 普通图片 | 支持（含位移 / 缩放 / 旋转线性关键帧） | 不支持 | 不支持 | 支持 | 支持 | in/out/group | 支持 | 支持 |
| 普通视频 | 支持（含位移 / 缩放 / 旋转线性关键帧） | 支持 | 不支持 | 支持 | 支持 | in/out/group | 支持 | 支持 |
| 音频 | 不支持 | 支持（含线性音量关键帧） | 支持 | 不支持 | 不支持 | 不支持 | 支持 | 不支持 |
| 普通文字 | 支持（含位移 / 缩放 / 旋转线性关键帧） | 不支持 | 不支持 | 不支持 | 不支持 | in/out/loop | 不支持 | 不支持 |
| 文字模板 | 支持整体位移 / 缩放 / 旋转及其线性关键帧 | 不支持 | 不支持 | 不支持 | 不支持 | 沿用模板内置动画 | 不支持 | 不支持 |
| sticker | 支持（含位移 / 缩放 / 旋转线性关键帧） | 不支持 | 不支持 | 不支持 | 支持 | in/out/loop | 不支持 | 不支持 |
| effect/filter | 不支持 | 不支持 | 不支持 | 不支持 | 不支持 | 不支持 | 不支持 | 不支持 |
## 10.3 按素材类型查阅

| 分类 | 章节 | 字段范围 |
|---|---|---|
| 公共结构 / 时间 | 第 3～4 章 | 草稿、轨道、Clip / Gap、TimeRange / RationalTime |
| 素材公共定义 | 5.1 | 媒体引用、来源、UUID、样式资源与资源参数 |
| 视频 | 5.2 | 来源、音量 / 变速、变换、裁剪、变形、动画、混合、标记 |
| 图片 | 5.3 | 来源、展示时长、变换、裁剪、变形、动画、混合、标记 |
| 音频 | 5.4 | 来源、音量 / 变速、淡入淡出、标记 |
| 文字 | 5.5 | 正文 / 字体 / 排版、背景、描边、阴影、弯曲、发光、变换、动画 |
| 贴纸 | 5.6 | 资源贴纸、资源、变换、变形、动画 |
| 特效 | 5.7 | 全局特效、资源、调节参数 |
| 滤镜 | 5.8 | 全局滤镜、资源、调节参数 |
| 转场 | 5.9 | Transition、对称偏移、邻接约束、转场资源 |
| AI / 账号 | 第 6～7 章 | 已有生成信息、参考素材与平台 UID 条件 |
