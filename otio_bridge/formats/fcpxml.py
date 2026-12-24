"""Final Cut Pro X FCPXML（1.7–1.11）与 OTIO 互转。

覆盖范围：主故事线（spine）、gap、连接片段（connected clips，lane>0 视频 / lane<0 音频）、
asset-clip / ref-clip / clip / title / video / audio 基础元素、素材资源、format、
序列与片段标记（marker）、常量变速（<timeMap> <-> OTIO LinearTimeWarp / FreezeFrame）。
变速曲线（多 timept）读入时丢弃并记入 fcpxml_import 报告；滤镜、调色、转场等不保留。
"""
from __future__ import annotations

import re
import uuid
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import opentimelineio as otio

from ..pathspec import basename, to_file_url
from ..otio_utils import (
    add_marker,
    clip_url,
    item_duration_at,
    item_start_at,
    make_range,
    new_clip,
    new_gap,
    new_track,
    set_timeline_rate,
    timeline_rate,
)
from ..timecode import format_seconds, fps_fraction, parse_seconds, seconds_to_frames
from .base import Options

SUPPORTED_VERSIONS = {"1.7", "1.8", "1.9", "1.10", "1.11"}
ITEM_TAGS = {"asset-clip", "ref-clip", "clip", "title", "video", "audio", "gap", "spine"}


# ---------------------------------------------------------------------------
# 读取
# ---------------------------------------------------------------------------

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(el, name):
    return [c for c in list(el) if _local(c.tag) == name]


def _first(el, name):
    for c in list(el):
        if _local(c.tag) == name:
            return c
    return None


def _all_desc(el, name):
    return [c for c in el.iter() if _local(c.tag) == name]


def _attr(el, name, default=None):
    if name in el.attrib:
        return el.attrib[name]
    for k, v in el.attrib.items():
        if _local(k) == name:
            return v
    return default


def _resolve_path(path) -> Path:
    p = Path(path)
    if p.is_dir():
        info = p / "Info.fcpxml"
        if info.is_file():
            return info
        cand = sorted(p.glob("*.fcpxml"))
        if cand:
            return cand[0]
    return p


def _fcpxml_report_drop(report, kind, name, reason):
    report["dropped_count"] += 1
    if len(report["dropped"]) < 50:
        report["dropped"].append({"kind": kind, "name": name, "reason": reason})


def _apply_time_map(el, clip, report: dict):
    """把 FCPXML <timeMap> 的常量 slope（媒体时间 / 时间线时间）映射为 OTIO 变速效果。"""
    tm = _first(el, "timeMap")
    if tm is None:
        return
    pts = []
    for pt in _children(tm, "timept"):
        t_attr = _attr(pt, "time")
        v_attr = _attr(pt, "value")
        if t_attr is None or v_attr is None:
            continue
        try:
            pts.append((float(parse_seconds(t_attr)), float(parse_seconds(v_attr))))
        except Exception:
            continue
    if len(pts) < 2:
        return
    slopes = []
    for (t1, v1), (t2, v2) in zip(pts, pts[1:]):
        dt = t2 - t1
        if dt <= 0:
            continue
        slopes.append((v2 - v1) / dt)
    if not slopes:
        return
    s0 = slopes[0]
    if any(abs(s - s0) > max(0.01, abs(s0) * 0.01) for s in slopes):
        _fcpxml_report_drop(report, "speed_ramp", "timeMap",
                            "变速曲线（多 timept）无法对应常量变速（已丢弃）")
        return
    scalar = abs(s0)
    if abs(scalar - 1.0) <= 0.005:
        return
    reverse = s0 < 0
    if scalar < 1e-6:
        eff = otio.schema.FreezeFrame(name="Speed")
        report["mapped"]["freeze"] += 1
    else:
        eff = otio.schema.LinearTimeWarp(name="Speed", time_scalar=scalar)
        report["mapped"]["speed"] += 1
    eff.metadata["otio_bridge"] = {"speed": scalar, "reverse": reverse, "source": "timeMap"}
    clip.effects.append(eff)


def read(path, opts: Options | None = None):
    opts = opts or Options()
    p = _resolve_path(path)
    root = ET.parse(p).getroot()
    if _local(root.tag) != "fcpxml":
        raise ValueError("不是 FCPXML 文件")

    resources = _first(root, "resources")
    formats = {}
    assets = {}
    if resources is not None:
        for f in _children(resources, "format"):
            fd = _attr(f, "frameDuration")
            rate = None
            if fd:
                try:
                    rate = 1 / parse_seconds(fd)
                except Exception:
                    rate = None
            formats[_attr(f, "id")] = {
                "rate": rate,
                "width": int(_attr(f, "width", 0) or 0),
                "height": int(_attr(f, "height", 0) or 0),
                "name": _attr(f, "name", "") or "",
            }
        for a in _children(resources, "asset"):
            src = None
            for mr in _children(a, "media-rep"):
                if src is None or (_attr(mr, "kind") in (None, "original-media")):
                    src = _attr(mr, "src") or src
            if not src:
                src = _attr(a, "src")
            assets[_attr(a, "id")] = {
                "name": _attr(a, "name", "") or "",
                "src": src or "",
                "start": _attr(a, "start"),
                "duration": _attr(a, "duration"),
                "hasVideo": _attr(a, "hasVideo") == "1",
                "hasAudio": _attr(a, "hasAudio") == "1",
                "format": _attr(a, "format"),
            }

    # 找 sequence：优先 project/sequence；多 project 时按 timeline_index 选择
    seq = None
    project_name = ""
    project = None
    projects = [el for el in root.iter() if _local(el.tag) == "project"]
    if projects:
        idx = int(getattr(opts, "timeline_index", 0) or 0)
        if idx < 0 or idx >= len(projects):
            raise ValueError(f"FCPXML 中共有 {len(projects)} 个 project，序号 {idx} 超出范围")
        project = projects[idx]
        project_name = _attr(project, "name", "") or ""
        seq = _first(project, "sequence")
    if seq is None:
        seq = next((e for e in root.iter() if _local(e.tag) == "sequence"), None)
    if seq is None:
        raise ValueError("FCPXML 中没有 sequence")

    fmt = formats.get(_attr(seq, "format"))
    rate = None
    if fmt and fmt.get("rate"):
        rate = fmt["rate"]
    if rate is None and opts.fps:
        rate = fps_fraction(opts.fps)
    if rate is None:
        for a in assets.values():
            f2 = formats.get(a.get("format"))
            if f2 and f2.get("rate"):
                rate = f2["rate"]
                break
    if rate is None:
        rate = Fraction(30)
    rate = fps_fraction(rate)

    width = fmt["width"] if fmt else 0
    height = fmt["height"] if fmt else 0

    def frames(v):
        return seconds_to_frames(parse_seconds(v), rate) if v not in (None, "") else 0

    timeline = otio.schema.Timeline(name=project_name or _attr(seq, "name", "") or "FCPXML Timeline")
    set_timeline_rate(timeline, rate)
    timeline.metadata["fcpxml"] = {
        "version": _attr(root, "version", "") or "",
        "format": {"width": width, "height": height,
                   "frameDuration": format_seconds(Fraction(1, 1) / rate, rate)},
    }

    video_layers: dict[int, list] = {0: []}
    audio_layers: dict[int, list] = {}
    seq_markers = []
    report = {"mapped": {"speed": 0, "freeze": 0}, "dropped": [], "dropped_count": 0}

    def item_from_element(el, default_kind="video"):
        tag = _local(el.tag)
        if tag == "gap":
            dur = frames(_attr(el, "duration"))
            return new_gap(dur, rate), dur
        if tag == "title":
            dur = frames(_attr(el, "duration"))
            name = _attr(el, "name", "") or "Title"
            clip = new_clip(name, rate=rate, start=0, duration=dur, url=None,
                            media_kind="text", metadata={"fcpxml": {"type": "title"}})
            return clip, dur
        if tag in ("asset-clip", "ref-clip", "clip", "video", "audio"):
            ref = _attr(el, "ref")
            asset = assets.get(ref, {})
            name = _attr(el, "name", "") or asset.get("name", "") or ""
            start = frames(_attr(el, "start"))
            dur_attr = _attr(el, "duration")
            if dur_attr:
                dur = frames(dur_attr)
            else:
                ad = frames(asset.get("duration"))
                dur = max(0, ad - start)
            url = asset.get("src") or None
            kind = default_kind
            if tag == "audio":
                kind = "audio"
            elif asset and not asset.get("hasVideo") and asset.get("hasAudio"):
                kind = "audio"
            clip = new_clip(name, rate=rate, start=start, duration=dur, url=url,
                            media_kind=kind,
                            metadata={"fcpxml": {"ref": ref or "", "type": tag}})
            # 素材完整时长（用于素材重链时按帧数匹配）
            asset_frames = frames(asset.get("duration"))
            if asset_frames:
                clip.metadata["fcpxml"]["asset_duration"] = asset_frames
            _apply_time_map(el, clip, report)
            _read_markers(el, clip, start)
            return clip, dur
        return None, 0

    def read_marker_elements(el):
        out = []
        for mk in _children(el, "marker"):
            out.append((frames(_attr(mk, "start")), frames(_attr(mk, "duration")),
                        _attr(mk, "value", "") or "", _attr(mk, "note", "") or ""))
        return out

    def _read_markers(el, clip, clip_start_frames):
        for st, du, val, note in read_marker_elements(el):
            add_marker(clip, val, st - clip_start_frames, du or 1, rate, note or None)

    def collect_connected(el, parent_offset, parent_source_start, depth=0):
        """把 el 的直接子连接片段收进各 lane。"""
        if depth > 8:
            return
        for ch in list(el):
            if _attr(ch, "lane") is None:
                continue
            try:
                lane = int(_attr(ch, "lane"))
            except (TypeError, ValueError):
                continue
            tag = _local(ch.tag)
            if tag not in ("asset-clip", "ref-clip", "clip", "title", "video", "audio"):
                continue
            local_off = frames(_attr(ch, "offset"))
            abs_start = parent_offset + (local_off - parent_source_start)
            kind = "audio" if lane < 0 else "video"
            item, dur = item_from_element(ch, default_kind=kind)
            if item is None:
                continue
            if lane < 0:
                audio_layers.setdefault(abs(lane), []).append((max(0, abs_start), item))
            else:
                video_layers.setdefault(lane, []).append((max(0, abs_start), item))
            collect_connected(ch, abs_start, item_start_of(ch, frames), depth + 1)

    def item_start_of(el, default):
        return frames(_attr(el, "start")) if _attr(el, "start") is not None else default

    spine = _first(seq, "spine")
    cursor = 0
    if spine is not None:
        for el in list(spine):
            tag = _local(el.tag)
            if tag == "transition":
                continue
            if tag not in ("asset-clip", "ref-clip", "clip", "title", "gap", "video", "audio"):
                continue
            offset = frames(_attr(el, "offset")) if _attr(el, "offset") is not None else cursor
            if offset > cursor:
                video_layers[0].append((cursor, new_gap(offset - cursor, rate)))
                cursor = offset
            item, dur = item_from_element(el)
            if item is None:
                continue
            video_layers[0].append((max(0, offset), item))
            src_start = item_start_of(el, 0)
            collect_connected(el, offset, src_start)
            cursor = max(cursor, offset + max(dur, 0))

    # 序列级标记
    for el in list(seq):
        if _local(el.tag) == "marker":
            seq_markers.append((frames(_attr(el, "start")), frames(_attr(el, "duration")),
                                _attr(el, "value", "") or "", _attr(el, "note", "") or ""))

    def build_track(name, kind, entries):
        track = new_track(name, kind)
        entries = sorted(entries, key=lambda x: x[0])
        cur = 0
        for start, item in entries:
            if start > cur:
                track.append(new_gap(start - cur, rate))
                cur = start
            track.append(item)
            cur = max(cur, start + max(0, int(round(item.duration().value)) if item.source_range else 0))
        timeline.tracks.append(track)

    for layer in sorted(video_layers):
        build_track(f"V{layer + 1}", "Video", video_layers[layer])
    for layer in sorted(audio_layers):
        build_track(f"A{layer}", "Audio", audio_layers[layer])

    for st, du, val, note in seq_markers:
        add_marker(timeline.tracks, val, st, du or 1, rate, note or None)

    timeline.metadata["otio_bridge"]["fcpxml_import"] = report
    return timeline


# ---------------------------------------------------------------------------
# 写入
# ---------------------------------------------------------------------------

def _media_src(url: str) -> str:
    """把媒体引用写成 ``src``：统一走 pathspec（双端一致）。

    - 已是 URL → 原样；
    - 本机存在的路径 → 保持旧行为（resolve 后转 file URI）；
    - 其它平台的绝对路径（Windows 盘符 / UNC / POSIX 绝对）→ 按**原产平台**转 file URI，
      不再在 macOS 上把 ``D:\\dir\\a.mp4`` 原样写出去、也不在 Windows 上把 ``/Users/...`` 当相对路径；
    - 相对路径 → 原样（不猜 base，保持向后兼容）。
    """
    return to_file_url(url)


def _iter_track_clips(track, rate=None):
    cur = 0
    out = []
    for item in track:
        if isinstance(item, otio.schema.Transition):
            continue
        dur = item_duration_at(item, rate) if item.source_range else 0
        out.append((cur, item, dur))
        cur += dur
    return out


def write(timeline, path, opts: Options | None = None):
    opts = opts or Options()
    version = str(opts.fcpxml_version or "1.7")
    if version not in SUPPORTED_VERSIONS:
        raise ValueError(f"不支持的 FCPXML 版本 {version}，可选: {', '.join(sorted(SUPPORTED_VERSIONS))}")

    rate = timeline_rate(timeline)
    fmt_md = (timeline.metadata.get("fcpxml") or {}).get("format") or {}
    width = int(fmt_md.get("width") or 1920)
    height = int(fmt_md.get("height") or 1080)

    root = ET.Element("fcpxml", {"version": version})
    resources = ET.SubElement(root, "resources")
    fmt_name = f"FFVideoFormat{height}p{round(float(rate))}"
    frame_dur = format_seconds(Fraction(1, 1) / rate, rate)
    ET.SubElement(resources, "format", {
        "id": "r1", "name": fmt_name, "frameDuration": frame_dur,
        "width": str(width), "height": str(height),
    })

    # 收集素材
    asset_ids: dict[str, str] = {}
    asset_info: dict[str, dict] = {}
    next_id = 2

    def ensure_asset(clip):
        nonlocal next_id
        url = clip_url(clip)
        if not url:
            return None
        if url in asset_ids:
            info = asset_info[url]
            info["duration"] = max(info["duration"], _clip_source_end(clip))
            return asset_ids[url]
        aid = f"r{next_id}"
        next_id += 1
        asset_ids[url] = aid
        is_audio = clip.metadata.get("otio_bridge", {}).get("media_kind") == "audio"
        asset_info[url] = {
            "id": aid, "name": clip.name or basename(url) or "clip",
            "src": _media_src(url), "duration": _clip_source_end(clip),
            "hasVideo": 0 if is_audio else 1, "hasAudio": 1 if is_audio else 1,
        }
        return aid

    def _clip_source_end(clip):
        if clip.source_range is None:
            return 0
        return int(round(clip.source_range.start_time.value + clip.source_range.duration.value))

    video_tracks = [t for t in timeline.tracks if t.kind != otio.schema.TrackKind.Audio]
    audio_tracks = [t for t in timeline.tracks if t.kind == otio.schema.TrackKind.Audio]

    # 先为所有 clip 建 asset（按出现顺序）
    for t in video_tracks + audio_tracks:
        for _, item, _ in _iter_track_clips(t, rate):
            if isinstance(item, otio.schema.Clip):
                ensure_asset(item)

    for url, info in asset_info.items():
        attrs = {
            "id": info["id"], "name": info["name"], "start": "0s",
            "duration": format_seconds(Fraction(info["duration"]) / rate, rate),
            "hasVideo": str(info["hasVideo"]), "hasAudio": str(info["hasAudio"]),
            "format": "r1",
        }
        if info["hasVideo"]:
            attrs["videoSources"] = "1"
        if info["hasAudio"]:
            attrs["audioSources"] = "1"
            attrs["audioChannels"] = "2"
            attrs["audioRate"] = "48000"
        a = ET.SubElement(resources, "asset", attrs)
        ET.SubElement(a, "media-rep", {"kind": "original-media", "src": info["src"]})

    library = ET.SubElement(root, "library")
    event = ET.SubElement(library, "event", {"name": "otio-bridge"})
    project = ET.SubElement(event, "project", {"name": timeline.name or "Timeline"})

    total_frames = 0
    for t in video_tracks:
        entries = _iter_track_clips(t, rate)
        if entries:
            total_frames = max(total_frames, entries[-1][0] + entries[-1][2])
    for t in audio_tracks:
        entries = _iter_track_clips(t, rate)
        if entries:
            total_frames = max(total_frames, entries[-1][0] + entries[-1][2])
    if timeline.tracks.source_range is not None:
        total_frames = max(total_frames, int(round(timeline.tracks.source_range.duration.value)))

    seq = ET.SubElement(project, "sequence", {
        "format": "r1", "duration": format_seconds(Fraction(total_frames) / rate, rate),
        "tcStart": "0s", "tcFormat": "NDF", "audioLayout": "stereo", "audioRate": "48k",
    })
    spine = ET.SubElement(seq, "spine")

    def tc(frames):
        return format_seconds(Fraction(int(round(frames))) / rate, rate)

    def add_item_children(el, clip, clip_timeline_start, clip_source_start):
        for mk in clip.markers:
            ms = mk.marked_range.start_time.value
            md = mk.marked_range.duration.value or 1
            ET.SubElement(el, "marker", {
                "start": tc(clip_source_start + ms),
                "duration": tc(md), "value": mk.name or "",
            })

    def clip_speed(clip):
        for eff in getattr(clip, "effects", None) or []:
            if isinstance(eff, otio.schema.FreezeFrame):
                return 0.0
            if isinstance(eff, otio.schema.LinearTimeWarp):
                return abs(float(eff.time_scalar or 0.0))
        return None

    def append_time_map(el, clip):
        """把 OTIO 常量变速写成 FCPXML <timeMap>（timept：time 时间线，value 媒体时间）。"""
        speed = clip_speed(clip)
        if speed is None or abs(speed - 1.0) <= 1e-6:
            return
        dur_frames = item_duration_at(clip, rate) if clip.source_range else 0
        tm = ET.SubElement(el, "timeMap")
        ET.SubElement(tm, "timept", {"time": tc(0), "value": tc(0), "interp": "linear"})
        ET.SubElement(tm, "timept", {"time": tc(dur_frames), "value": tc(dur_frames * speed), "interp": "linear"})

    def make_asset_clip(clip, offset, lane=None):
        aid = ensure_asset(clip)
        attrs = {
            "ref": aid or "r1", "offset": tc(offset), "name": clip.name or "",
            "start": tc(item_start_at(clip, rate) if clip.source_range else 0),
            "duration": tc(item_duration_at(clip, rate) if clip.source_range else 0),
        }
        if lane is not None:
            attrs["lane"] = str(lane)
        return ET.Element("asset-clip", attrs)

    spine_entries = []  # (start, dur, element, source_start)
    cursor = 0
    primary = video_tracks[0] if video_tracks else None
    if primary is not None:
        for start, item, dur in _iter_track_clips(primary, rate):
            if start > cursor:
                g = ET.SubElement(spine, "gap", {"offset": tc(cursor), "duration": tc(start - cursor)})
                spine_entries.append((cursor, start - cursor, g, 0))
                cursor = start
            if isinstance(item, otio.schema.Gap):
                g = ET.SubElement(spine, "gap", {"offset": tc(start), "duration": tc(dur)})
                spine_entries.append((start, dur, g, 0))
                cursor = start + dur
                continue
            if not isinstance(item, otio.schema.Clip):
                cursor = start + dur
                continue
            el = make_asset_clip(item, start)
            spine.append(el)
            src_start = item.source_range.start_time.value if item.source_range else 0
            add_item_children(el, item, start, src_start)
            append_time_map(el, item)
            spine_entries.append((start, dur, el, src_start))
            cursor = start + dur

    def find_parent_spine(start):
        for s, d, el, src in spine_entries:
            if s <= start < s + max(d, 1):
                return s, d, el, src
        return None

    def attach_connected(track, lane):
        for start, item, dur in _iter_track_clips(track, rate):
            if not isinstance(item, otio.schema.Clip):
                continue
            parent = find_parent_spine(start)
            if parent is None:
                # 追加 gap 以承载
                gap_start = cursor
                if start < gap_start:
                    continue
                g = ET.SubElement(spine, "gap", {"offset": tc(gap_start), "duration": tc(start - gap_start + max(dur, 1))})
                spine_entries.append((gap_start, start - gap_start + max(dur, 1), g, 0))
                parent = spine_entries[-1]
            ps, pd, pel, psrc = parent
            local_off = psrc + (start - ps)
            el = make_asset_clip(item, local_off, lane=lane)
            pel.append(el)
            src_start = item.source_range.start_time.value if item.source_range else 0
            for mk in item.markers:
                ms = mk.marked_range.start_time.value
                md = mk.marked_range.duration.value or 1
                ET.SubElement(el, "marker", {
                    "start": tc(src_start + ms), "duration": tc(md), "value": mk.name or "",
                })
            append_time_map(el, item)

    for i, t in enumerate(video_tracks[1:], start=1):
        attach_connected(t, i)
    for i, t in enumerate(audio_tracks, start=1):
        attach_connected(t, -i)

    # 时间线（Stack）标记
    for mk in timeline.tracks.markers:
        ET.SubElement(seq, "marker", {
            "start": tc(mk.marked_range.start_time.value),
            "duration": tc(mk.marked_range.duration.value or 1),
            "value": mk.name or "",
        })

    ET.indent(root, space="  ")
    body = ET.tostring(root, encoding="unicode")
    text = '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n' + body + "\n"
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
