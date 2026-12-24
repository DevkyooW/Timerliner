"""格式适配器公共类型。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import opentimelineio as otio


@dataclass
class Options:
    # 读取
    fps: Optional[float] = None          # EDL/无帧率信息格式使用
    out_fps: Optional[float] = None      # 写 OTIOZ 时的目标时间线帧率（不覆盖可读到的输入速率）
    timeline_index: int = 0               # drt/drp 多时间线选择
    xml_source: str = "auto"              # XML 来源软件：auto / premiere / resolve / fcp7 / fcpx
    # 写入
    fcpxml_version: str = "1.7"           # FCPXML 版本：1.7 ~ 1.11
    template: Optional[str] = None        # otio -> drp 时的模板 drp
    copy_media: bool = False              # otioz 打包/提取时复制媒体
    base_dir: Optional[str] = None        # 媒体相对路径基准目录
    jianying: bool = True                 # otioz 写入时保留/补全剪映 metadata
    drop_frame: Optional[bool] = None     # EDL 时间码是否丢帧
    jypack_timeline: int = 0              # jypack 多时间线时读取第几条
    jypack_extract_media: bool = False    # jypack 转出时输所选时间线素材到 <timelineName>_clips
    relink_dirs: list = field(default_factory=list)   # 素材重链时额外搜索的目录
    media_map: dict = field(default_factory=dict)     # {media_key: 本地素材路径}（UI 弹窗确认的链接结果）
    relink_weak: bool = False             # 允许按内容（帧数/帧率/编码/文件名相似）自动重链
    approx: bool = False                  # 实验性近似转换（曲线变速→常量、轨道标记→片段标记等）


@dataclass
class FormatHandler:
    name: str
    label: str
    extensions: tuple = ()
    can_read: bool = True
    can_write: bool = True
    read: Optional[Callable] = None
    write: Optional[Callable] = None
    sniff: Optional[Callable] = None
    meta: dict = field(default_factory=dict)


def check_timeline(timeline) -> otio.schema.Timeline:
    if not isinstance(timeline, otio.schema.Timeline):
        raise TypeError("adapter 必须返回 opentimelineio.schema.Timeline")
    return timeline


def ensure_parent(path) -> Path:
    p = Path(path)
    if p.parent and not p.parent.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
    return p
