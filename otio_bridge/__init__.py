"""otio-bridge: 以 OpenTimelineIO 为中枢的时间线格式互转工具。

支持的格式：
  otio / otioz（含剪映 OTIOZ 协议）
  fcpxml（1.7–1.11）
  xmeml（FCP7 XML / Premiere XML / DaVinci XML，通用 .xml 自动识别）
  drt / drp（DaVinci Resolve 时间线 / 项目导出包）
  edl（CMX3600，兼容 .edr 扩展名）
  aaf（基础 Composition，依赖 pyaaf2）
  jypack / 剪映草稿（draft_content.json）
"""

__version__ = "0.1.0"
