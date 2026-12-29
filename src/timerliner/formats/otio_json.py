"""OTIO (.otio) 与 OTIOZ (.otioz) 的读写。

OTIOZ 双层约定：
  - 官方公开标准（opts.jianying=False）：version.txt + content.otio + media/，
    完整保留 OpenTimelineIO 标准表达（effects / transitions / markers / metadata 等），应转尽转；
  - 剪映优化（opts.jianying=True，默认）：在官方包结构之上按剪映专业版 OTIO
    开放草稿协议裁剪 / 收敛字段（补全 canvas、material_id、speed，移除不支持字段），
    可选 extra/aigc_info.json、extra/account.json。
"""
from __future__ import annotations

import copy
import json
import mimetypes
import re
import shutil
import uuid
import zipfile
from pathlib import Path

import opentimelineio as otio

from ..pathspec import local_path, sanitize_filename
from ..otio_utils import (
    approx_constant_speed,
    clip_url,
    move_timeline_markers_to_clips,
    timeline_rate,
)
from ..timecode import fps_fraction
from .base import Options

OTIOZ_CONTENT = "content.otio"


def read_otio(path, opts: Options | None = None):
    p = Path(path)
    if zipfile.is_zipfile(p):
        return read_otioz(p)
    text = p.read_text(encoding="utf-8-sig")
    return parse_otio_text(text)


def parse_otio_text(text: str):
    obj = json.loads(text)
    if not isinstance(obj, dict) or obj.get("OTIO_SCHEMA") != "Timeline.1":
        raise ValueError("content.otio 根对象必须是 Timeline.1")
    return otio.adapters.read_from_string(text, "otio_json")


def read_otioz(path):
    p = Path(path)
    with zipfile.ZipFile(p) as z:
        names = z.namelist()
        if OTIOZ_CONTENT not in names:
            # 兼容少数大小写 / 子目录错误
            cand = [n for n in names if n.lower().endswith("content.otio")]
            if not cand:
                raise ValueError("OTIOZ 根目录缺少 content.otio")
            name = cand[0]
        else:
            name = OTIOZ_CONTENT
        text = z.read(name).decode("utf-8-sig")
    tl = _apply_jianying_speed(parse_otio_text(text))
    ob = dict(tl.metadata.get("otio_bridge") or {})
    ob.setdefault("source_archive", str(p.resolve()))
    tl.metadata["otio_bridge"] = ob
    return tl


def _apply_jianying_speed(timeline):
    """读 .otioz 时把协议字段还原成 OTIO/本工具约定。

    剪映协议（4.4 / 5.2.2）：`source_range.duration` 是**变速前源长度**，播放时长 = 源长度 ÷ speed；
    OpenTimelineIO 的变速用 `LinearTimeWarp` 表示。本工具各适配器约定 `source_range.duration` = 播放时长、
    变速用 `LinearTimeWarp`。因此读入时：duration ÷= speed，并补一个 LinearTimeWarp。
    """
    for clip in timeline.find_children(otio.schema.Clip):
        try:
            jy = clip.metadata.get("jianying") or {}
            speed_raw = jy.get("speed") if hasattr(jy, "get") else None
        except Exception:  # noqa: BLE001
            speed_raw = None
        if speed_raw is None:
            continue
        try:
            speed = float(speed_raw)
        except (TypeError, ValueError):
            continue
        if speed <= 0 or abs(speed - 1.0) < 1e-9:
            continue
        sr = clip.source_range
        if sr is None:
            continue
        try:
            new_dur = otio.opentime.RationalTime(float(sr.duration.value) / speed, sr.duration.rate)
            clip.source_range = otio.opentime.TimeRange(start_time=sr.start_time, duration=new_dur)
        except Exception:  # noqa: BLE001
            continue
        has_warp = any(isinstance(e, otio.schema.LinearTimeWarp) for e in (clip.effects or []))
        if not has_warp:
            eff = otio.schema.LinearTimeWarp(name="Speed", time_scalar=speed)
            eff.metadata["otio_bridge"] = {"speed": speed, "source": "jianying"}
            clip.effects.append(eff)
    return timeline


def dump_otio_json(timeline) -> str:
    raw = otio.adapters.write_to_string(timeline, "otio_json")
    obj = json.loads(raw)
    return json.dumps(obj, ensure_ascii=False, indent=2)


def write_otio(timeline, path, opts: Options | None = None):
    opts = opts or Options()
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.suffix.lower() == ".otioz" or p.suffix.lower() == ".zip":
        return write_otioz(timeline, p, opts)
    p.write_text(dump_otio_json(timeline), encoding="utf-8")


def _iter_clips(timeline):
    for track in timeline.tracks:
        for item in track:
            yield item
            if isinstance(item, otio.schema.Stack):
                for sub in item:
                    yield sub


def _local_file(url: str, base_dir: str | None) -> Path | None:
    """把媒体引用换算成本地路径。

    统一走 ``pathspec.local_path``：file URL（含 ``file://localhost/D:/x`` 盘符与 UNC）、
    Windows 反斜杠相对路径、POSIX 绝对路径在 Windows / macOS 上得到一致结果；
    其它 scheme（http(s) 等）返回 None。
    """
    return local_path(url, base_dir, unquote_plain=True)


def _ratio_str(width, height) -> str:
    from math import gcd
    g = gcd(int(width), int(height)) or 1
    return f"{int(width) // g}:{int(height) // g}"


def _ensure_jianying_metadata(doc):
    """按剪映 OTIOZ 协议补全最小 metadata：画布与每个素材的 material_id。"""
    jy = doc.metadata.get("jianying")
    if not jy:
        doc.metadata["jianying"] = {}
        jy = doc.metadata["jianying"]
    canvas = jy.get("canvas")
    if not canvas:
        jy["canvas"] = {}
        canvas = jy["canvas"]
    width = int(canvas.get("width") or 1920)
    height = int(canvas.get("height") or 1080)
    canvas["width"] = width
    canvas["height"] = height
    if not canvas.get("ratio"):
        canvas["ratio"] = _ratio_str(width, height)
    seen = set()
    for item in _iter_clips(doc):
        if not isinstance(item, otio.schema.Clip):
            continue
        ref = item.media_reference
        if ref is None:
            continue
        rmd = ref.metadata.get("jianying")
        if not rmd:
            ref.metadata["jianying"] = {}
            rmd = ref.metadata["jianying"]
        mid = rmd.get("material_id")
        if not mid:
            rmd["material_id"] = str(uuid.uuid4())
        else:
            seen.add(mid)


def _strip_unsupported_otioz_keys(obj):
    """去掉剪映 OTIO 协议不认识的 OTIO 对象字段。

    OpenTimelineIO 0.18 会给 Item（Stack/Track/Clip/Gap）序列化 ``"color": null``，
    剪映桌面端导入时会报「不支持color」。协议 V1.0.0 没有 color 字段，写 .otioz 时移除。
    """
    if isinstance(obj, dict):
        if "OTIO_SCHEMA" in obj:
            obj.pop("color", None)
        for v in obj.values():
            _strip_unsupported_otioz_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            _strip_unsupported_otioz_keys(v)
    return obj


def _clip_refs(clip):
    """Clip.2 的 media_references 字典 + Clip.1 的 media_reference，全部返回。"""
    refs = []
    try:
        mr = clip.media_references
        if mr:
            refs = list(mr.values())
    except Exception:  # noqa: BLE001
        refs = []
    if not refs:
        try:
            ref = clip.media_reference
            if ref is not None:
                refs = [ref]
        except Exception:  # noqa: BLE001
            refs = []
    return refs


def _drop_jianying_unsupported(obj):
    """剪映 OTIO 协议不支持非空的标准 OTIO ``effects``（协议 3.4/4.1/9.2）。

    协议把变速放在 ``Clip.metadata.jianying.speed``（0.1～100 的固定倍率），而不是标准 OTIO
    ``effects``。OpenTimelineIO 0.18 会给每个 Item 序列化 ``"effects": []``，剪映解析器对
    ``effects`` 字段一律拒绝。写 ``.otioz`` 时把 ``effects`` 字段整体去掉；其中常量变速
    ``LinearTimeWarp`` 转写到 ``metadata.jianying.speed``（前提：新倍率在 0.1～100、非曲线变速、
    目标对象还没有 speed），其余（FreezeFrame、曲线变速等）丢弃。丢弃的项记录到所属对象的
    ``metadata.otio_bridge.otioz_dropped_effects``，以便回查。
    """
    if isinstance(obj, dict):
        if "OTIO_SCHEMA" in obj and "effects" in obj:
            effects = obj.pop("effects", None) or []
            if effects:
                dropped = []
                mapped_speed = None
                for eff in effects:
                    if not isinstance(eff, dict):
                        continue
                    item = {"schema": str(eff.get("OTIO_SCHEMA") or ""),
                            "name": str(eff.get("name") or "")}
                    if eff.get("time_scalar") is not None:
                        item["time_scalar"] = eff.get("time_scalar")
                    src = ((eff.get("metadata") or {}).get("otio_bridge") or {})
                    if isinstance(src, dict) and src.get("source"):
                        item["source"] = src.get("source")
                    schema = str(eff.get("OTIO_SCHEMA") or "")
                    if schema.startswith("LinearTimeWarp") and mapped_speed is None:
                        try:
                            scalar = float(eff.get("time_scalar"))
                        except (TypeError, ValueError):
                            scalar = None
                        variable = bool(isinstance(src, dict) and src.get("variable"))
                        if scalar is not None and not variable and 0.1 <= scalar <= 100 \
                                and abs(scalar - 1.0) > 1e-9:
                            mapped_speed = scalar
                            item["mapped_to"] = "metadata.jianying.speed"
                    dropped.append(item)
                if mapped_speed is not None:
                    md = obj.setdefault("metadata", {})
                    if not isinstance(md, dict):
                        md = {}
                        obj["metadata"] = md
                    jy = md.setdefault("jianying", {})
                    if isinstance(jy, dict):
                        jy["speed"] = int(mapped_speed) if float(mapped_speed).is_integer() else mapped_speed
                        ob = md.setdefault("otio_bridge", {})
                        if isinstance(ob, dict):
                            ob["otioz_mapped_speed"] = jy["speed"]
                        # OTIO/本工具约定 source_range.duration = 播放时长；剪映协议要求它是
                        # 变速前的源截取长度（播放时长 = 源长度 ÷ speed），这里乘回 speed。
                        sr = obj.get("source_range")
                        dur = sr.get("duration") if isinstance(sr, dict) else None
                        if isinstance(dur, dict) and dur.get("value") is not None:
                            try:
                                dur["value"] = float(dur["value"]) * float(mapped_speed)
                            except (TypeError, ValueError):
                                pass
                if dropped:
                    md = obj.setdefault("metadata", {})
                    if not isinstance(md, dict):
                        md = {}
                        obj["metadata"] = md
                    ob = md.setdefault("otio_bridge", {})
                    if isinstance(ob, dict):
                        # 记录上限 50 条（每对象），避免大量滤镜把 metadata 撑大
                        ob["otioz_dropped_effects"] = dropped[:50]
                        ob["otioz_dropped_effects_count"] = len(dropped)
        # 空的 markers 数组同样去掉（有内容才保留；剪映支持 Marker.2）
        if "OTIO_SCHEMA" in obj and isinstance(obj.get("markers"), list) and not obj["markers"]:
            obj.pop("markers", None)
        # ExternalReference 的可选空字段：剪映协议里没有，留空会触发未知字段校验
        if str(obj.get("OTIO_SCHEMA", "")).startswith("ExternalReference"):
            for k in ("available_image_bounds", "available_range"):
                if obj.get(k) is None:
                    obj.pop(k, None)
        for v in obj.values():
            _drop_jianying_unsupported(v)
    elif isinstance(obj, list):
        for v in obj:
            _drop_jianying_unsupported(v)
    return obj


def _payload_duration(obj):
    sr = obj.get("source_range")
    if not isinstance(sr, dict):
        return None
    d = sr.get("duration")
    if not isinstance(d, dict):
        return None
    try:
        return float(d.get("value") or 0)
    except (TypeError, ValueError):
        return None


def _drop_zero_duration_items(root):
    """剪映不接受时长为 0 的片段/空隙（报「时间参数无效，请检查起点、时长和帧率」）。

    读取端已经会把这类条目回推/跳过；这里再兜底：从各轨 ``children`` 里移除
    Clip/Gap 中 duration <= 0 的条目，并记录到 ``metadata.otio_bridge.otioz_dropped_zero_duration``。
    """
    dropped = []

    def visit(obj):
        if isinstance(obj, dict):
            children = obj.get("children")
            if isinstance(children, list):
                kept = []
                for ch in children:
                    if isinstance(ch, dict):
                        schema = str(ch.get("OTIO_SCHEMA") or "")
                        if schema.startswith("Clip.") or schema.startswith("Gap."):
                            dur = _payload_duration(ch)
                            if dur is not None and dur <= 0:
                                dropped.append({"schema": schema, "name": str(ch.get("name") or "")})
                                continue
                    kept.append(ch)
                obj["children"] = kept
            for v in obj.values():
                visit(v)
        elif isinstance(obj, list):
            for v in obj:
                visit(v)

    visit(root)
    if dropped:
        md = root.setdefault("metadata", {})
        if isinstance(md, dict):
            ob = md.setdefault("otio_bridge", {})
            if isinstance(ob, dict):
                ob["otioz_dropped_zero_duration"] = dropped
    return dropped


def _drop_empty_tracks(root):
    """去掉没有任何子项的轨道（Stack 里的空 Track）。"""
    removed = []
    tracks = root.get("tracks")
    if isinstance(tracks, dict) and isinstance(tracks.get("children"), list):
        kept = []
        for tr in tracks["children"]:
            if isinstance(tr, dict) and str(tr.get("OTIO_SCHEMA", "")).startswith("Track.") \
                    and not (tr.get("children") or []):
                removed.append(str(tr.get("name") or ""))
                continue
            kept.append(tr)
        tracks["children"] = kept
    if removed:
        md = root.setdefault("metadata", {})
        if isinstance(md, dict):
            ob = md.setdefault("otio_bridge", {})
            if isinstance(ob, dict):
                ob["otioz_dropped_empty_tracks"] = removed
    return removed


def _rt_seconds(rt):
    if not isinstance(rt, dict):
        return None
    try:
        value = float(rt.get("value") or 0)
        rate = float(rt.get("rate") or 0)
    except (TypeError, ValueError):
        return None
    if rate <= 0:
        return None
    return value / rate


def _item_duration_seconds(item):
    if not isinstance(item, dict):
        return None
    sr = item.get("source_range")
    if not isinstance(sr, dict):
        return None
    return _rt_seconds(sr.get("duration"))


def _has_jianying_metadata(obj) -> bool:
    """剪映原生转场必须带 metadata.jianying.resource（resource_id + effect_id，协议 5.9.2/5.9.3）。"""
    md = obj.get("metadata") if isinstance(obj, dict) else None
    if not isinstance(md, dict):
        return False
    jy = md.get("jianying")
    if not isinstance(jy, dict):
        return False
    res = jy.get("resource")
    if not isinstance(res, dict):
        return False
    if not str(res.get("resource_id") or "").strip():
        return False
    if not str(res.get("effect_id") or "").strip():
        return False
    return True


def _playback_duration_seconds(item):
    """片段实际播放时长：source_range 时长 ÷ metadata.jianying.speed（协议 4.4 / 5.2.2）。"""
    dur = _item_duration_seconds(item)
    if dur is None:
        return None
    md = item.get("metadata") if isinstance(item, dict) else None
    jy = md.get("jianying") if isinstance(md, dict) else None
    if isinstance(jy, dict):
        try:
            speed = float(jy.get("speed") or 1)
        except (TypeError, ValueError):
            speed = 1.0
        if speed > 0:
            dur = dur / speed
    return dur


def _valid_jianying_transition(children, idx):
    """校验剪映原生转场（带 metadata.jianying.resource 的 Transition）是否仍在合法位置。"""
    tr = children[idx]
    prev = children[idx - 1] if idx - 1 >= 0 else None
    nxt = children[idx + 1] if idx + 1 < len(children) else None
    for item in (prev, nxt):
        if not isinstance(item, dict):
            return False
        schema = str(item.get("OTIO_SCHEMA") or "")
        if not (schema.startswith("Clip.1") or schema.startswith("Clip.2")):
            return False
        if item.get("enabled") is False:
            return False
    in_s = _rt_seconds(tr.get("in_offset"))
    out_s = _rt_seconds(tr.get("out_offset"))
    if in_s is None or out_s is None or in_s <= 0 or in_s != out_s:
        return False
    pdur = _playback_duration_seconds(prev)
    ndur = _playback_duration_seconds(nxt)
    if pdur is None or ndur is None:
        return False
    if (in_s + out_s) > min(pdur, ndur) / 2 + 1e-9:
        return False
    return True


def _drop_unmapped_transitions(root):
    """剪映 12.1.0 导入不带原生 metadata.jianying 的 Transition.1 会报「草稿数据校验失败」。

    实测（12.1.0.15067）：即便是标准 OTIO 的 SMPTE_Dissolve，导入也会失败；
    只有带剪映原生 metadata.jianying 的转场才有机会还原成草稿里的转场素材。
    因此写 .otioz 时丢弃来自 XML/FCPXML/EDL 等外部格式的转场（记录到
    metadata.otio_bridge.otioz_dropped_transitions），时间线时长不变；剪映自己
    导出的转场（带 metadata.jianying 且仍满足相邻同轨、对称正偏移、时长合法）保留。
    """
    dropped = []
    tracks = root.get("tracks") if isinstance(root, dict) else None
    if not isinstance(tracks, dict) or not isinstance(tracks.get("children"), list):
        return dropped
    for track in tracks["children"]:
        if not isinstance(track, dict) or not isinstance(track.get("children"), list):
            continue
        children = track["children"]
        kept = []
        # 先按原顺序遍历；删除时用索引判断相邻项（跳过已删/其它 Transition）
        for i, ch in enumerate(children):
            if isinstance(ch, dict) and str(ch.get("OTIO_SCHEMA", "")).startswith("Transition."):
                keep = _has_jianying_metadata(ch) and _valid_jianying_transition(children, i)
                if not keep:
                    dropped.append({
                        "track": str(track.get("name") or ""),
                        "name": str(ch.get("name") or ""),
                        "transition_type": str(ch.get("transition_type") or ""),
                        "in_offset": ch.get("in_offset"),
                        "out_offset": ch.get("out_offset"),
                        "reason": "剪映 OTIOZ 只接受带 metadata.jianying 的原生转场（已丢弃，时间线不变）",
                    })
                    continue
            kept.append(ch)
        track["children"] = kept
    if dropped:
        md = root.setdefault("metadata", {})
        if isinstance(md, dict):
            ob = md.setdefault("otio_bridge", {})
            if isinstance(ob, dict):
                ob["otioz_dropped_transitions"] = dropped
    return dropped


def _reuse_material_ids(root):
    """同一目标素材（target_url）复用同一个 material_id，避免剪映生成重复素材。"""
    by_url = {}

    def visit(o):
        if isinstance(o, dict):
            if o.get("OTIO_SCHEMA") == "Clip.2" and isinstance(o.get("media_references"), dict):
                refs = o["media_references"].values()
            elif o.get("OTIO_SCHEMA") == "Clip.1" and isinstance(o.get("media_reference"), dict):
                refs = [o["media_reference"]]
            else:
                refs = []
            for ref in refs:
                if not isinstance(ref, dict):
                    continue
                url = str(ref.get("target_url") or "")
                if not url:
                    continue
                md = ref.get("metadata")
                if not isinstance(md, dict):
                    md = {}
                    ref["metadata"] = md
                jy = md.get("jianying")
                if not isinstance(jy, dict):
                    jy = {}
                    md["jianying"] = jy
                mid = jy.get("material_id")
                if url in by_url:
                    if by_url[url] and mid != by_url[url]:
                        jy["material_id"] = by_url[url]
                elif mid:
                    by_url[url] = mid
            for v in list(o.values()):
                visit(v)
        elif isinstance(o, list):
            for v in o:
                visit(v)

    visit(root)
    return root


_ALLOWED_CANVAS_RATIOS = {"original", "16:9", "9:16", "1:1", "4:3", "3:4", "4:5", "21:9",
                          "2.35:1", "1.85:1", "3:2", "2:3"}
_MARKER_COLORS = {"PINK", "RED", "ORANGE", "YELLOW", "GREEN", "CYAN", "BLUE", "PURPLE",
                  "MAGENTA", "BLACK", "WHITE"}
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


def _sanitize_jianying_metadata(root):
    """按剪映协议 V1.0.0 收敛字段取值范围（不改时间线结构）。

    覆盖协议里容易踩的枚举 / 格式约束：
      - `global_start_time` 只能省略或为 0（3.1）；
      - `metadata.jianying.canvas.ratio` 只能取协议枚举（3.3）；尺寸已知时直接省略 ratio；
      - `metadata.jianying.version` 必须是 a.b.c（1.3）；
      - `metadata.jianying.material_id` 必须是 UUID（5.1.3）；
      - `metadata.jianying.speed` 必须在 0.1～100（5.2.2 / 5.4.2）；
      - Stack / Track 的 `markers` 只能省略或 []（3.4 / 3.5），非空时丢弃并记录；
      - Clip 的 `markers` 必须是 Marker.2，颜色取协议枚举（5.2.9 等）。
    """
    if not isinstance(root, dict):
        return root

    gst = root.get("global_start_time")
    if isinstance(gst, dict) and _rt_seconds(gst) not in (None, 0.0):
        root.pop("global_start_time", None)

    dropped_markers = []

    def visit(o):
        if isinstance(o, dict):
            schema = str(o.get("OTIO_SCHEMA") or "")
            md = o.get("metadata")
            if isinstance(md, dict):
                jy = md.get("jianying")
                if isinstance(jy, dict):
                    if "version" in jy and not _VERSION_RE.match(str(jy.get("version") or "")):
                        jy.pop("version", None)
                    mid = jy.get("material_id")
                    if mid is not None and not _UUID_RE.match(str(mid)):
                        jy["material_id"] = str(uuid.uuid4())
                    if "speed" in jy:
                        try:
                            sp = float(jy["speed"])
                        except (TypeError, ValueError):
                            sp = None
                        if sp is None or not (0.1 <= sp <= 100):
                            jy.pop("speed", None)
                        elif float(sp).is_integer():
                            jy["speed"] = int(sp)
            if schema.startswith(("Stack.", "Track.")) and isinstance(o.get("markers"), list) and o["markers"]:
                dropped_markers.append({"schema": schema, "count": len(o["markers"])})
                o.pop("markers", None)
            if schema.startswith("Clip.") and isinstance(o.get("markers"), list) and o["markers"]:
                kept = []
                for mk in o["markers"]:
                    if not isinstance(mk, dict):
                        continue
                    mk["OTIO_SCHEMA"] = "Marker.2"
                    color = str(mk.get("color") or "RED").upper()
                    mk["color"] = color if color in _MARKER_COLORS else "RED"
                    for k in ("name", "comment"):
                        if mk.get(k) is None:
                            mk[k] = ""
                        elif not isinstance(mk[k], str):
                            mk[k] = str(mk[k])
                    kept.append(mk)
                if kept:
                    o["markers"] = kept
                else:
                    o.pop("markers", None)
            for v in list(o.values()):
                visit(v)
        elif isinstance(o, list):
            for v in o:
                visit(v)

    visit(root)

    md = root.get("metadata")
    jy = md.get("jianying") if isinstance(md, dict) else None
    if isinstance(jy, dict):
        canvas = jy.get("canvas")
        if isinstance(canvas, dict):
            if canvas.get("ratio") not in _ALLOWED_CANVAS_RATIOS:
                if canvas.get("width") and canvas.get("height"):
                    canvas.pop("ratio", None)
                else:
                    canvas["ratio"] = "original"

    if dropped_markers:
        md = root.setdefault("metadata", {})
        if isinstance(md, dict):
            ob = md.setdefault("otio_bridge", {})
            if isinstance(ob, dict):
                ob["otioz_dropped_markers"] = dropped_markers
    return root


def _conform_time_rate(root, rate, skip=()) -> dict:
    """把 payload 里所有 RationalTime 统一到时间线帧率（不改秒数，只换表达）。

    剪映 OTIOZ 协议没有独立的项目帧率字段，草稿帧率只能从 RationalTime.rate 读取。
    输入时间线里片段/空隙/标记/源偏移的 rate 可能各不相同（混合帧率、素材源帧率），
    不统一时剪映会按第一条时间值推断，导致草稿帧率不是用户想要的。
    这里以时间线帧率（或用户显式指定的 fps）为基准：value = round(秒数 × 帧率)。
    正时长四舍五入后为 0 时保底 1 帧；原本就是 0 的（点标记等）保持 0。

    ``skip`` 里的键不进入（标准 OTIOZ 只统一轨道时间时用来跳过媒体引用的 available_range）。
    """
    rf = float(rate)
    stats = {"rescaled": 0, "max_error_frames": 0.0}

    def visit(o, key=None):
        if isinstance(o, dict):
            if o.get("OTIO_SCHEMA") == "RationalTime.1":
                try:
                    value = float(o.get("value"))
                    r = float(o.get("rate") or 0)
                except (TypeError, ValueError):
                    return
                if r <= 0:
                    return
                frames = value / r * rf
                new_value = int(round(frames))
                if key == "duration" and value > 0 and new_value < 1:
                    new_value = 1
                err = abs(frames - new_value)
                if err > stats["max_error_frames"]:
                    stats["max_error_frames"] = err
                if abs(r - rf) > 1e-9 or abs(frames - new_value) > 1e-9:
                    stats["rescaled"] += 1
                o["value"] = new_value
                o["rate"] = rf if rf != int(rf) else int(rf)
                return
            for k, v in list(o.items()):
                if k in skip:
                    continue
                visit(v, k)
        elif isinstance(o, list):
            for v in o:
                visit(v)

    visit(root)
    return stats


def _symmetrize_native_transitions(doc, warnings: list) -> int:
    """实验性近似：把带剪映原生 metadata 的不对称转场对称化（in_offset = out_offset = 较小值）。"""
    changed = 0
    for track in doc.tracks:
        for item in track:
            if not isinstance(item, otio.schema.Transition):
                continue
            try:
                jy = item.metadata.get("jianying") or {}
            except Exception:  # noqa: BLE001
                continue
            res = jy.get("resource") if hasattr(jy, "get") else None
            if not isinstance(res, dict) or not res.get("resource_id") or not res.get("effect_id"):
                continue
            in_off = item.in_offset
            out_off = item.out_offset
            if in_off is None or out_off is None:
                continue
            a = float(in_off.value) / float(in_off.rate or 1)
            b = float(out_off.value) / float(out_off.rate or 1)
            if abs(a - b) < 1e-9 or min(a, b) <= 0:
                continue
            m = min(a, b)
            rate = float(in_off.rate or 1)
            item.in_offset = otio.opentime.RationalTime(m * rate, rate)
            item.out_offset = otio.opentime.RationalTime(m * rate, rate)
            changed += 1
            warnings.append({
                "kind": "transition", "name": item.name or "",
                "reason": f"不对称转场（in {a:.3f}s / out {b:.3f}s）已对称化为 {m:.3f}s（实验性近似）",
            })
    return changed


def _intify_rational_time(obj):
    """把 RationalTime 里恰好为整数的 value / rate 写成整数（对齐剪映协议示例的写法）。"""
    if isinstance(obj, dict):
        if obj.get("OTIO_SCHEMA") == "RationalTime.1":
            for k in ("value", "rate"):
                v = obj.get(k)
                if isinstance(v, float) and v.is_integer():
                    obj[k] = int(v)
        for v in obj.values():
            _intify_rational_time(v)
    elif isinstance(obj, list):
        for v in obj:
            _intify_rational_time(v)
    return obj


def write_otioz(timeline, path, opts: Options | None = None):
    """打包 .otioz（ZIP 根目录 content.otio + media/）。

    - ``opts.jianying=True``（默认，剪映优化）：按剪映专业版 OTIO 开放草稿协议裁剪 / 收敛
      （去掉 color / effects / 非原生转场 / 轨道标记、统一时间值到时间线帧率、补 canvas 与
      material_id、写 version.txt）。
    - ``opts.jianying=False``（标准 OTIOZ）：完整保留 OTIO 表达，不做任何剪映专属处理。
    - ``opts.copy_media=True`` 时把引用到的本地媒体复制进 ``media/`` 并改写 target_url。
    - ``opts.approx=True``（实验性，仅剪映优化时生效）：曲线变速→常量、轨道标记→片段标记、
      不对称原生转场→对称。
    """
    opts = opts or Options()
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)

    doc = timeline
    media_files: dict[str, Path] = {}   # arcname -> 本地源文件（先收集，再改 target_url）
    zip_media: dict[str, tuple[Path, str]] = {}  # arcname -> (源 ZIP, 包内条目名)
    approx_warnings: list[dict] = []
    if opts.copy_media or opts.jianying:
        doc = otio.adapters.read_from_string(dump_otio_json(timeline), "otio_json")
        if opts.jianying:
            _ensure_jianying_metadata(doc)
            if opts.approx:
                # 实验性近似：目标（剪映）表达不了的内容换成最接近的简单表达
                approx_warnings.extend(approx_constant_speed(doc))
                approx_warnings.extend(move_timeline_markers_to_clips(doc))
                _symmetrize_native_transitions(doc, approx_warnings)
        if opts.copy_media:
            base = Path(opts.base_dir) if opts.base_dir else p.parent
            src_archive_raw = ((timeline.metadata.get("otio_bridge") or {}).get("source_archive")
                               if hasattr(timeline, "metadata") else None)
            src_archive = Path(src_archive_raw) if src_archive_raw else None
            src_zip_index: dict[str, str] = {}
            src_zip_by_name: dict[str, str] = {}
            if src_archive and src_archive.is_file() and zipfile.is_zipfile(src_archive):
                try:
                    with zipfile.ZipFile(src_archive) as sz:
                        for zn in sz.namelist():
                            if zn.endswith("/"):
                                continue
                            norm = zn.replace("\\", "/")
                            src_zip_index[norm.lower()] = zn
                            src_zip_by_name.setdefault(Path(norm).name.lower(), zn)
                except Exception:  # noqa: BLE001
                    src_archive = None
            else:
                src_archive = None

            used_arcs: set[str] = set()
            for item in _iter_clips(doc):
                if not isinstance(item, otio.schema.Clip):
                    continue
                url = clip_url(item)
                src = _local_file(url, str(base))
                z_entry = None
                if (src is None or not src.is_file()) and src_archive and url:
                    norm_u = url.replace("\\", "/").lstrip("./")
                    z_entry = src_zip_index.get(norm_u.lower()) or src_zip_by_name.get(basename(url).lower())
                if (src is None or not src.is_file()) and not z_entry:
                    continue
                # ZIP 条目名不能带反斜杠（Windows 解包会当目录）/ 非法字符：统一清洗
                raw_name = src.name if (src is not None and src.is_file()) else Path(z_entry.replace("\\", "/")).name
                arc_name = sanitize_filename(raw_name)
                arc = f"media/{arc_name}"
                if arc.lower() in used_arcs and media_files.get(arc) != src and zip_media.get(arc) != (src_archive, z_entry):
                    stem, ext = Path(arc_name).stem, Path(arc_name).suffix
                    n = 1
                    while f"media/{stem}_{n}{ext}".lower() in used_arcs:
                        n += 1
                    arc = f"media/{stem}_{n}{ext}"
                used_arcs.add(arc.lower())
                if src is not None and src.is_file():
                    media_files.setdefault(arc, src)
                elif z_entry and src_archive:
                    zip_media.setdefault(arc, (src_archive, z_entry))
                for ref in _clip_refs(item):
                    try:
                        if getattr(ref, "target_url", ""):
                            ref.target_url = arc
                    except Exception:  # noqa: BLE001
                        continue

    payload_obj = json.loads(dump_otio_json(doc))
    explicit_fps = opts.out_fps or opts.fps
    # 时间线帧率：显式 --fps > 时间线 metadata hint > 片段 rate（见 timeline_rate）。
    target_rate = fps_fraction(explicit_fps) if explicit_fps else timeline_rate(timeline)

    if opts.jianying:
        # 剪映优化专属的兼容记录；标准 OTIOZ 不注入任何自定义元数据
        md = payload_obj.get("metadata") if isinstance(payload_obj, dict) else None
        if not isinstance(md, dict):
            md = {}
            payload_obj["metadata"] = md
        ob = md.get("otio_bridge")
        if not isinstance(ob, dict):
            ob = {}
            md["otio_bridge"] = ob
        # ---- 剪映优化：按剪映 OTIO 协议裁剪 / 收敛 ----
        ob["rate"] = f"{target_rate.numerator}/{target_rate.denominator}"
        _strip_unsupported_otioz_keys(payload_obj)
        _drop_jianying_unsupported(payload_obj)
        # 剪映草稿帧率只能从 RationalTime.rate 推断：统一所有时间值到时间线帧率
        stats = _conform_time_rate(payload_obj, target_rate)
        _drop_zero_duration_items(payload_obj)
        _drop_empty_tracks(payload_obj)
        _reuse_material_ids(payload_obj)
        _sanitize_jianying_metadata(payload_obj)
        _drop_unmapped_transitions(payload_obj)
        _intify_rational_time(payload_obj)
        ob["otioz_timeline_rate"] = {
            "fps": round(float(target_rate), 6),
            "source": "fps" if explicit_fps else "timeline",
            "rescaled_times": stats["rescaled"],
        }
        if approx_warnings:
            ob["otioz_approx"] = approx_warnings
    else:
        # ---- 标准 OTIOZ：按 OpenTimelineIO 官方公开标准，应转尽转 ----
        # 完整保留 effects / transitions / markers / metadata / global_start_time /
        # 媒体 available_range 与原始帧率，不写入任何剪映专属字段或裁剪。
        if explicit_fps:
            # 只有显式指定 fps 时才统一轨道时间；媒体引用的 available_range 保持素材自身帧率
            tracks_obj = payload_obj.get("tracks")
            if isinstance(tracks_obj, (dict, list)):
                _conform_time_rate(
                    tracks_obj, target_rate, skip=("media_references", "media_reference"))
            gst = payload_obj.get("global_start_time")
            if isinstance(gst, dict):
                _conform_time_rate(gst, target_rate)

    payload = json.dumps(payload_obj, ensure_ascii=False, indent=2)
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        # 官方 OTIOZ 包结构：version.txt + content.otio + media/（媒体按官方约定不压缩）
        z.writestr("version.txt", "1.0.0", compress_type=zipfile.ZIP_DEFLATED)
        z.writestr(OTIOZ_CONTENT, payload.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        for arc, src in media_files.items():
            z.write(src, arc, compress_type=zipfile.ZIP_STORED)
        if zip_media:
            opened: dict[Path, zipfile.ZipFile] = {}
            try:
                for arc, (sz_path, inner_name) in zip_media.items():
                    sz = opened.get(sz_path)
                    if sz is None:
                        sz = opened[sz_path] = zipfile.ZipFile(sz_path, "r")
                    z.writestr(arc, sz.read(inner_name), compress_type=zipfile.ZIP_STORED)
            finally:
                for sz in opened.values():
                    sz.close()


def read(path, opts: Options | None = None):
    return read_otio(path, opts)


def write(timeline, path, opts: Options | None = None):
    write_otio(timeline, path, opts)
