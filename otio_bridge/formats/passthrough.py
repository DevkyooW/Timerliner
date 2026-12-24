"""无损透传辅助：把 XML 元素原样存进 OTIO metadata（普通 dict），写回时原样还原。

用途：读取端遇到目标中枢（OTIO）没有原生表达、但源格式有的内容（滤镜、变速曲线关键帧、
转场细节、轨道标志等），不直接丢弃，而是以 ``{"tag", "attrib", "text", "children"}`` 的结构
挂到 OTIO 对象的 metadata 上。写回同一格式时原样输出（无损往返）；写 OTIO / 标准 OTIOZ 时随
metadata 保留；写不支持的格式时由各写出端丢弃并记入导出报告。
"""
from __future__ import annotations

import xml.etree.ElementTree as ET


def local_name(tag: str) -> str:
    return str(tag).rsplit("}", 1)[-1]


def el_to_obj(el) -> dict:
    """Element → {"tag", "attrib", "text", "children"}（纯 JSON 可序列化）。"""
    return {
        "tag": local_name(el.tag),
        "attrib": {str(k): str(v) for k, v in el.attrib.items()},
        "text": (el.text or "").strip() or None,
        "children": [el_to_obj(c) for c in list(el)],
    }


def _pairs(value):
    """兼容 OTIO AnyDictionary / 普通 dict。"""
    if value is None:
        return []
    if hasattr(value, "items"):
        return list(value.items())
    return []


def _seq(value):
    if value is None:
        return []
    if isinstance(value, (str, bytes)):
        return []
    try:
        return list(value)
    except TypeError:
        return []


def obj_to_el(parent, obj):
    """把 el_to_obj 的结果还原成 Element，挂到 parent 下。"""
    tag = str(obj.get("tag") or "item") if hasattr(obj, "get") else "item"
    attrib = {str(k): str(v) for k, v in _pairs(obj.get("attrib") if hasattr(obj, "get") else None)}
    el = ET.SubElement(parent, tag, attrib)
    text = obj.get("text") if hasattr(obj, "get") else None
    if text:
        el.text = str(text)
    for ch in _seq(obj.get("children") if hasattr(obj, "get") else None):
        if hasattr(ch, "get"):
            obj_to_el(el, ch)
    return el


def obj_text(obj, path: str, default: str = "") -> str:
    """按 ``a/b/c`` 路径取子元素文本。"""
    cur = obj
    for part in path.split("/"):
        if not hasattr(cur, "get"):
            return default
        nxt = None
        for ch in _seq(cur.get("children")):
            if hasattr(ch, "get") and str(ch.get("tag")) == part:
                nxt = ch
                break
        if nxt is None:
            return default
        cur = nxt
    text = cur.get("text") if hasattr(cur, "get") else None
    return str(text) if text is not None else default


def find_child(obj, tag: str):
    for ch in _seq(obj.get("children") if hasattr(obj, "get") else None):
        if hasattr(ch, "get") and str(ch.get("tag")) == tag:
            return ch
    return None
