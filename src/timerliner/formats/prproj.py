"""Adobe Premiere Pro 工程（.prproj）与 OTIO 互转。

.prproj 说明（对照社区逆向资料 + 真实 2023–2026 工程结构）：
- 文件是 UTF-8 XML（`<PremiereData Version="3">`），常见为 gzip 压缩（魔数 1F 8B），也可能未压缩；
- 不是树形嵌套，而是"扁平对象图"：Sequence / TrackGroup / Track / TrackItem / SubClip /
  MasterClip / Clip / MediaSource / Media 都是根节点子元素，用 ObjectID / ObjectUID 与
  ObjectRef / ObjectURef 互相引用；
- 所有时间用 ticks：254016000000 ticks = 1 秒。

读取：把对象图还原成 OTIO 轨道 / 片段 / 变速 / 转场。
写出：按同样结构生成最小可用的工程（实验性；Premiere 对未知对象较敏感，建议在真实工程里验证）。
"""
from __future__ import annotations

import gzip
import uuid
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import opentimelineio as otio

from ..pathspec import basename
from ..otio_utils import (
    item_duration_at,
    add_marker,
    clip_url,
    new_clip,
    new_gap,
    new_track,
    set_timeline_rate,
    timeline_rate,
)
from ..timecode import fps_fraction, nominal_fps
from .base import Options

TICKS_PER_SECOND = 254016000000

# 固定媒体类型 GUID（Sequence.TrackGroups 的 <First>）
_VIDEO_MT = "228cda18-3625-4d2d-951e-348879e4ed93"
_AUDIO_MT = "80b8e3d5-6dca-4195-aefb-cb5f407ab009"
_DATA_MT = "d8143ffe-eec4-4d2a-a909-d5f7bf094dc5"

_CLASS_IDS = {
    "Project": "62ad66dd-0dcd-42da-a660-6d8fbde94876",
    "Sequence": "6a15d903-8739-11d5-af2d-9b7855ad8974",
    "VideoTrackGroup": "9e9abf7a-0918-49c2-91ae-991b5dde77bb",
    "AudioTrackGroup": "9b9238b9-53a8-4cc3-b03f-b36246d052e6",
    "DataTrackGroup": "b714b71d-6838-48dd-9b77-db19088ced7e",
    "VideoClipTrack": "f68dcd81-8805-11d5-af2d-9bfa89d4ddd4",
    "VideoClipTrackItem": "368b0406-29e3-4923-9fcd-094fbf9a1089",
    "AudioClipTrackItem": "064ec682-9ba6-11d5-af2d-9ca32c7d6164",
    "SubClip": "e0c58dc9-dbdd-4166-aef7-5db7e3f22e84",
    "MasterClip": "fb11c33a-b0a9-4465-aa94-b6d5db2628cf",
    "Media": "7a5c103e-f3ac-4391-b6b4-7cc3d2f9a7ff",
    "ClipProjectItem": "cb4e0ed7-aca1-4171-8525-e3658dec06dd",
    "BinProjectItem": "dbfd6653-24da-480e-a35e-ba45e9504e4b",
    "VideoClip": "9308dbef-2440-4acb-9ab2-953b9a4e82ec",
}


# ---------------------------------------------------------------------------
# XML 读取辅助
# ---------------------------------------------------------------------------

def _load_root(path) -> ET.Element:
    raw = Path(path).read_bytes()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return ET.fromstring(raw)


def _t(el, name, default=""):
    if el is None:
        return default
    c = el.find(name)
    if c is None or c.text is None:
        return default
    return c.text.strip()


def _int(v, default=0):
    try:
        return int(float(str(v).strip()))
    except (TypeError, ValueError):
        return default


def _float(v, default=1.0):
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return default


def _ticks_to_frames(ticks, fps: Fraction) -> int:
    return int(round(Fraction(int(ticks), TICKS_PER_SECOND) * fps))


def _build_index(root: ET.Element):
    by_id: dict[str, ET.Element] = {}
    by_uid: dict[str, ET.Element] = {}
    for ch in list(root):
        oid = ch.get("ObjectID")
        if oid:
            by_id[oid] = ch
        uid = ch.get("ObjectUID")
        if uid:
            by_uid[uid] = ch
    return by_id, by_uid


class _Resolver:
    def __init__(self, by_id, by_uid):
        self.by_id = by_id
        self.by_uid = by_uid

    def ref(self, el):
        if el is None:
            return None
        oid = el.get("ObjectRef")
        if oid:
            return self.by_id.get(oid)
        uid = el.get("ObjectURef")
        if uid:
            return self.by_uid.get(uid)
        return None

    def child_ref(self, el, name):
        if el is None:
            return None
        c = el.find(name)
        return self.ref(c) if c is not None else None


def _fps_from_track_group(tg) -> Fraction | None:
    if tg is None:
        return None
    fr = None
    tgi = tg.find("TrackGroup")
    if tgi is not None:
        fr = _t(tgi, "FrameRate", "")
    if not fr:
        fr = _t(tg, "FrameRate", "")
    val = _int(fr, 0)
    if val <= 0:
        return None
    return fps_fraction(Fraction(TICKS_PER_SECOND, val))


def _media_path_for_subclip(res: _Resolver, subclip, kind: str) -> str:
    if subclip is None:
        return ""
    clip_el = res.child_ref(subclip, "Clip")
    if clip_el is None:
        clip_el = subclip
    # VideoClip/AudioClip 内嵌 <Clip><Source>...
    inner = clip_el.find("Clip")
    container = inner if inner is not None else clip_el
    src_el = res.ref(container.find("Source")) if container is not None and container.find("Source") is not None else None
    if src_el is None:
        return ""
    ms = src_el.find("MediaSource")
    media_el = None
    if ms is not None:
        media_el = res.ref(ms.find("Media"))
    if media_el is None:
        media_el = res.ref(src_el.find("Media"))
    if media_el is None:
        return ""
    p = _t(media_el, "FilePath", "") or _t(media_el, "ActualMediaFilePath", "")
    return p


def _speed_for_clip(subclip, res: _Resolver) -> tuple[float, bool]:
    clip_el = res.child_ref(subclip, "Clip")
    if clip_el is None:
        return 1.0, False
    container = clip_el.find("Clip")
    if container is None:
        container = clip_el
    sp = _float(_t(container, "PlaybackSpeed", "1"), 1.0)
    rev = False
    if sp < 0:
        sp = abs(sp)
        rev = True
    return sp, rev


def _read_track_items(res: _Resolver, track_el, kind: str, rate, report: dict):
    """返回该轨道的 OTIO 条目列表 [(start_frame, item)]。"""
    items = []
    transitions = []
    mapped = report["mapped"]
    if track_el is None:
        return items
    ct = track_el.find("ClipTrack")
    if ct is None:
        return items, transitions

    def walk_items(container_name, is_transition):
        box = ct.find(container_name)
        if box is None:
            return
        tis = box.find("TrackItems")
        if tis is None:
            return
        for ti in tis.findall("TrackItem"):
            target = res.ref(ti)
            if target is None:
                continue
            item_el = target.find("ClipTrackItem") if not is_transition else target.find("TransitionTrackItem")
            if item_el is None:
                item_el = target
            ti_node = item_el.find("TrackItem")
            start = _int(_t(ti_node, "Start", "0"))
            end = _int(_t(ti_node, "End", "0"))
            if is_transition:
                transitions.append((target, item_el, start, end))
            else:
                items.append((target, item_el, start, end))

    walk_items("ClipItems", False)
    walk_items("TransitionItems", True)

    out: list[tuple[int, object]] = []
    clip_spans: list[tuple[int, int, otio.schema.Clip]] = []
    for target, item_el, start_ticks, end_ticks in items:
        st_frame = _ticks_to_frames(start_ticks, rate)
        en_frame = _ticks_to_frames(end_ticks, rate)
        dur = max(0, en_frame - st_frame)
        subclip = res.child_ref(item_el, "SubClip")
        name = _t(subclip, "Name", "") if subclip is not None else ""
        url = _media_path_for_subclip(res, subclip, kind) if subclip is not None else ""
        clip_el = res.child_ref(subclip, "Clip") if subclip is not None else None
        in_frames = 0
        speed = 1.0
        rev = False
        if subclip is not None and clip_el is not None:
            container = clip_el.find("Clip")
            if container is None:
                container = clip_el
            in_ticks = _int(_t(container, "InPoint", "0"))
            in_frames = _ticks_to_frames(in_ticks, rate)
            speed, rev = _speed_for_clip(subclip, res)
        if not name:
            name = basename(url) if url else "Clip"
        md = {"prproj": {"in_ticks": _int(_t(clip_el.find("Clip") if (clip_el is not None and clip_el.find("Clip") is not None) else None, "InPoint", "0")),
                          "subclip": _t(subclip, "Name", "") if subclip is not None else ""}}
        clip = new_clip(name, rate=rate, start=in_frames, duration=dur, url=url or None,
                        media_kind=kind, metadata=md)
        if abs(speed - 1.0) > 1e-6:
            if speed <= 1e-6:
                eff = otio.schema.FreezeFrame(name="Speed")
                mapped["freeze"] += 1
            else:
                eff = otio.schema.LinearTimeWarp(name="Speed", time_scalar=speed)
                mapped["speed"] += 1
            eff.metadata["otio_bridge"] = {"speed": speed, "reverse": rev, "source": "PlaybackSpeed"}
            clip.effects.append(eff)
        out.append((st_frame, clip))
        clip_spans.append((st_frame, st_frame + dur, clip))

    # 转场：按中点定位到时间线切点
    for target, item_el, start_ticks, end_ticks in transitions:
        name = _t(item_el, "DisplayName", "") or _t(item_el, "MatchName", "") or "Transition"
        match = _t(item_el, "MatchName", "")
        st_frame = _ticks_to_frames(start_ticks, rate)
        en_frame = _ticks_to_frames(end_ticks, rate)
        dur = en_frame - st_frame
        if dur <= 0:
            continue
        cut = (st_frame + en_frame) // 2
        # 找到跨越该切点的相邻片段
        has_adj = (any(abs(c[1] - cut) <= 1 for c in clip_spans)
                   and any(abs(c[0] - cut) <= 1 for c in clip_spans))
        if not has_adj:
            report["dropped"].append({"kind": "transition", "name": name, "reason": "转场不在片段切点上（已丢弃）"})
            report["dropped_count"] += 1
            continue
        tr = otio.schema.Transition(
            name=name,
            transition_type=(otio.schema.TransitionTypes.SMPTE_Dissolve
                             if "dissolve" in (name + " " + match).lower()
                             else otio.schema.TransitionTypes.Custom),
            in_offset=otio.opentime.RationalTime(float(cut - st_frame), float(rate)),
            out_offset=otio.opentime.RationalTime(float(en_frame - cut), float(rate)),
        )
        tr.metadata["prproj"] = {"match_name": match, "display_name": name}
        out.append((cut, tr))
        mapped["transitions"] += 1

    return sorted(out, key=lambda x: (x[0], 0 if isinstance(x[1], otio.schema.Transition) else 1)), []


def _list_sequences(res: _Resolver):
    seqs = [el for el in res.by_uid.values() if el.tag == "Sequence"]
    return seqs


def read(path, opts: Options | None = None):
    opts = opts or Options()
    root = _load_root(path)
    if root.tag != "PremiereData":
        raise ValueError("不是 Premiere Pro 工程 (.prproj)：根元素不是 <PremiereData>")
    by_id, by_uid = _build_index(root)
    res = _Resolver(by_id, by_uid)
    seqs = _list_sequences(res)
    if not seqs:
        raise ValueError(".prproj 中没有找到 Sequence")
    idx = int(getattr(opts, "timeline_index", 0) or 0)
    if idx < 0 or idx >= len(seqs):
        raise ValueError(f".prproj 中共有 {len(seqs)} 个序列，序号 {idx} 超出范围")
    seq = seqs[idx]

    name = _t(seq, "Name", "") or "Premiere Sequence"
    # 找到视频轨组与音频轨组
    video_tg = audio_tg = None
    tg_box = seq.find("TrackGroups")
    if tg_box is not None:
        for tg in tg_box.findall("TrackGroup"):
            i = _int(tg.get("Index", "0"))
            second = res.ref(tg.find("Second")) if tg.find("Second") is not None else None
            if i == 0:
                video_tg = second
            elif i == 1:
                audio_tg = second
    rate = _fps_from_track_group(video_tg)
    if rate is None:
        rate = fps_fraction(opts.fps or 25)
    if opts.fps:
        rate = fps_fraction(opts.fps)

    width = height = 0
    if video_tg is not None:
        fr = _t(video_tg, "FrameRect", "")
        if fr:
            parts = [p.strip() for p in fr.split(",")]
            if len(parts) >= 4:
                width, height = _int(parts[2], 0), _int(parts[3], 0)

    timeline = otio.schema.Timeline(name=name)
    set_timeline_rate(timeline, rate)
    timeline.metadata["prproj"] = {
        "project_version": root.find("Project").get("Version", "") if root.find("Project") is not None else "",
        "sequence_id": seq.get("ObjectUID", ""),
        "sequence_index": idx,
        "sequence_count": len(seqs),
        "format": {"width": width, "height": height},
    }
    report = {"mapped": {"speed": 0, "freeze": 0, "transitions": 0, "clips": 0},
              "dropped": [], "dropped_count": 0}

    def add_tracks(tg, kind):
        if tg is None:
            return
        tgi = tg.find("TrackGroup")
        tracks_box = tgi.find("Tracks") if tgi is not None else None
        if tracks_box is None:
            return
        for tr_node in tracks_box.findall("Track"):
            track_el = res.ref(tr_node)
            if track_el is None:
                continue
            tidx = _int(tr_node.get("Index", "0")) + 1
            track = new_track(f"{kind[0].upper()}{tidx}", kind)
            entries, _ = _read_track_items(res, track_el, kind, rate, report)
            cur = 0
            for st, item in entries:
                if st > cur:
                    track.append(new_gap(st - cur, rate))
                    cur = st
                track.append(item)
                if isinstance(item, otio.schema.Clip):
                    report["mapped"]["clips"] += 1
                    dur = int(round(item.source_range.duration.value))
                    cur = st + dur
            timeline.tracks.append(track)

    add_tracks(video_tg, "video")
    add_tracks(audio_tg, "audio")

    timeline.metadata["otio_bridge"]["prproj_import"] = report
    return timeline


# ---------------------------------------------------------------------------
# 写出（实验性）
# ---------------------------------------------------------------------------

class _IdGen:
    def __init__(self, start=1000):
        self.n = start

    def new_id(self) -> str:
        self.n += 1
        return str(self.n)


def _uid() -> str:
    return str(uuid.uuid4())


def _ticks(frames: float, rate: Fraction) -> int:
    return int(round(Fraction(float(frames)) / rate * TICKS_PER_SECOND))


def _clip_speed(clip) -> tuple[float, bool]:
    for eff in getattr(clip, "effects", None) or []:
        meta = {}
        try:
            meta = eff.metadata.get("otio_bridge") or {}
        except Exception:
            meta = {}
        if isinstance(eff, otio.schema.FreezeFrame):
            return 0.0, bool(meta.get("reverse", False)) if hasattr(meta, "get") else False
        if isinstance(eff, otio.schema.LinearTimeWarp):
            s = float(eff.time_scalar or 0.0)
            rev = s < 0
            if hasattr(meta, "get") and meta.get("reverse"):
                rev = True
            return abs(s), rev
    return 1.0, False


def _iter_track(track, rate=None):
    cur = 0
    for item in track:
        if isinstance(item, otio.schema.Transition):
            yield cur, item, None
            continue
        dur = item_duration_at(item, rate) if item.source_range else 0
        yield cur, item, dur
        cur += dur


def write(timeline, path, opts: Options | None = None):
    """写出实验性的 .prproj（gzip XML）。"""
    opts = opts or Options()
    rate = timeline_rate(timeline)
    rate = fps_fraction(rate)
    md = timeline.metadata.get("prproj") or {}
    fmt_md = md.get("format") or {}
    width = int(fmt_md.get("width") or 1920)
    height = int(fmt_md.get("height") or 1080)
    ticks_per_frame = int(round(TICKS_PER_SECOND / float(rate)))

    video_tracks = [t for t in timeline.tracks if t.kind != otio.schema.TrackKind.Audio]
    audio_tracks = [t for t in timeline.tracks if t.kind == otio.schema.TrackKind.Audio]

    total = 0
    for t in video_tracks + audio_tracks:
        for st, item, dur in _iter_track(t, rate):
            if dur is not None:
                total = max(total, st + dur)

    root = ET.Element("PremiereData", {"Version": "3"})
    ids = _IdGen(1000)
    next_id = 500
    objs: list[ET.Element] = []  # 根级其它对象

    # --- Project ---
    root.append(ET.Element("Project", {"ObjectRef": "1"}))
    project = ET.SubElement(root, "Project", {
        "ObjectID": "1", "ClassID": _CLASS_IDS["Project"], "Version": "42",
    })
    root_item_uid = _uid()
    ET.SubElement(project, "RootProjectItem", {"ObjectURef": root_item_uid})
    ET.SubElement(project, "NextSequenceID").text = "2"
    ET.SubElement(project, "NextID").text = "100000"

    # Root bin
    root_item = ET.SubElement(root, "RootProjectItem", {
        "ObjectUID": root_item_uid, "ClassID": _CLASS_IDS["BinProjectItem"], "Version": "1",
    })
    pi = ET.SubElement(root_item, "ProjectItem", {"Version": "1"})
    ET.SubElement(pi, "Name").text = "Root"

    # --- Sequence ---
    seq_uid = _uid()
    video_tg_id = ids.new_id()
    audio_tg_id = ids.new_id()
    data_tg_id = ids.new_id()

    seq = ET.SubElement(root, "Sequence", {
        "ObjectUID": seq_uid, "ClassID": _CLASS_IDS["Sequence"], "Version": "11",
    })
    tgs = ET.SubElement(seq, "TrackGroups", {"Version": "1"})
    for idx, (guid, target_id) in enumerate(((_VIDEO_MT, video_tg_id), (_AUDIO_MT, audio_tg_id), (_DATA_MT, data_tg_id))):
        tg = ET.SubElement(tgs, "TrackGroup", {"Version": "1", "Index": str(idx)})
        ET.SubElement(tg, "First").text = guid
        ET.SubElement(tg, "Second", {"ObjectRef": target_id})
    ET.SubElement(seq, "Name").text = timeline.name or "Timeline"
    ET.SubElement(seq, "ID").text = "1"

    # 每个片段写出自己的 Media / MediaSource / MasterClip / SubClip（扁平对象图）
    def build_tracks(kind, tracks, tg_id):
        nonlocal next_id
        tg_el = ET.SubElement(root, f"{'Video' if kind == 'video' else 'Audio'}TrackGroup", {
            "ObjectID": tg_id, "ClassID": _CLASS_IDS["VideoTrackGroup" if kind == "video" else "AudioTrackGroup"],
            "Version": "13" if kind == "video" else "6",
        })
        tgi = ET.SubElement(tg_el, "TrackGroup", {"Version": "1"})
        tracks_box = ET.SubElement(tgi, "Tracks", {"Version": "1"})
        if kind == "video":
            ET.SubElement(tgi, "FrameRate").text = str(ticks_per_frame)
            ET.SubElement(tgi, "NextTrackID").text = str(len(tracks) + 1)
            ET.SubElement(tg_el, "FrameRect").text = f"0,0,{width},{height}"
            ET.SubElement(tg_el, "PixelAspectRatio").text = "1,1"
        else:
            ET.SubElement(tgi, "FrameRate").text = str(int(round(TICKS_PER_SECOND / 48000)))
            ET.SubElement(tgi, "NextTrackID").text = str(len(tracks) + 1)

        for ti, track in enumerate(tracks):
            track_uid = _uid()
            ET.SubElement(tracks_box, "Track", {"Index": str(ti), "ObjectURef": track_uid})
            track_el = ET.SubElement(root, f"{'Video' if kind == 'video' else 'Audio'}ClipTrack", {
                "ObjectUID": track_uid,
                "Version": "1",
            })
            if kind == "video":
                track_el.set("ClassID", _CLASS_IDS["VideoClipTrack"])
            ct = ET.SubElement(track_el, "ClipTrack", {"Version": "2"})
            trk = ET.SubElement(ct, "Track", {"Version": "3"})
            ET.SubElement(trk, "IsLocked").text = "false"
            ET.SubElement(trk, "Index").text = str(ti)
            ET.SubElement(trk, "IsMuted").text = "false"
            ET.SubElement(trk, "IsSyncLocked").text = "true"
            ET.SubElement(trk, "ID").text = str(ti + 1)
            clip_items = ET.SubElement(ct, "ClipItems", {"Version": "3"})
            track_items = ET.SubElement(clip_items, "TrackItems", {"Version": "1"})
            trans_items_box = ET.SubElement(ct, "TransitionItems", {"Version": "3"})
            trans_items = ET.SubElement(trans_items_box, "TrackItems", {"Version": "1"})

            clip_index = 0
            trans_index = 0
            for st, item, dur in _iter_track(track, rate):
                if isinstance(item, otio.schema.Transition):
                    # 转场对象（尽力而为）
                    t_id = str(next_id); next_id += 1
                    ET.SubElement(trans_items, "TrackItem", {"Index": str(trans_index), "ObjectRef": t_id})
                    trans_index += 1
                    tr_el = ET.SubElement(root, "VideoTransitionTrackItem" if kind == "video" else "AudioTransitionTrackItem", {
                        "ObjectID": t_id, "Version": "5",
                    })
                    tti = ET.SubElement(tr_el, "TransitionTrackItem", {"Version": "3"})
                    tn = ET.SubElement(tti, "TrackItem", {"Version": "3"})
                    in_off = int(round(item.in_offset.value)) if item.in_offset is not None else 0
                    out_off = int(round(item.out_offset.value)) if item.out_offset is not None else 0
                    ET.SubElement(tn, "Start").text = str(_ticks(max(0, st - in_off), rate))
                    ET.SubElement(tn, "End").text = str(_ticks(st + out_off, rate))
                    ET.SubElement(tti, "DisplayName").text = item.name or "Cross Dissolve"
                    ET.SubElement(tti, "MatchName").text = "AE.ADBE Cross Dissolve New"
                    continue
                if isinstance(item, otio.schema.Gap):
                    continue
                if not isinstance(item, otio.schema.Clip):
                    continue
                item_id = str(next_id); next_id += 1
                ET.SubElement(track_items, "TrackItem", {"Index": str(clip_index), "ObjectRef": item_id})
                clip_index += 1
                item_el = ET.SubElement(root, "VideoClipTrackItem" if kind == "video" else "AudioClipTrackItem", {
                    "ObjectID": item_id, "ClassID": _CLASS_IDS["VideoClipTrackItem" if kind == "video" else "AudioClipTrackItem"],
                    "Version": "6",
                })
                cti = ET.SubElement(item_el, "ClipTrackItem", {"Version": "8"})
                tn = ET.SubElement(cti, "TrackItem", {"Version": "3"})
                ET.SubElement(tn, "Start").text = str(_ticks(st, rate))
                ET.SubElement(tn, "End").text = str(_ticks(st + dur, rate))

                # SubClip + Clip + MediaSource + Media
                sub_id = str(next_id); next_id += 1
                ET.SubElement(cti, "SubClip", {"ObjectRef": sub_id})
                sub = ET.SubElement(root, "SubClip", {
                    "ObjectID": sub_id, "ClassID": _CLASS_IDS["SubClip"], "Version": "5",
                })
                src_in = int(round(item.source_range.start_time.value)) if item.source_range else 0
                speed, rev = _clip_speed(item)
                url = clip_url(item)
                name = item.name or (basename(url) if url else "Clip")
                vms_id = str(next_id + 100000); next_id += 1
                mc_uid = _uid()
                media_uid = _uid()

                clip_id = str(next_id); next_id += 1
                ET.SubElement(sub, "Clip", {"ObjectRef": clip_id})
                ET.SubElement(sub, "MasterClip", {"ObjectURef": mc_uid})
                ET.SubElement(sub, "Name").text = name

                clip_el = ET.SubElement(root, "VideoClip" if kind == "video" else "AudioClip", {
                    "ObjectID": clip_id, "Version": "11",
                })
                if kind == "video":
                    clip_el.set("ClassID", _CLASS_IDS["VideoClip"])
                c = ET.SubElement(clip_el, "Clip", {"Version": "18"})
                ET.SubElement(c, "Source", {"ObjectRef": vms_id})
                ET.SubElement(c, "InPoint").text = str(_ticks(src_in, rate))
                src_dur = dur * (abs(speed) if speed else 0) if speed else dur
                if speed == 0:
                    src_dur = dur
                ET.SubElement(c, "OutPoint").text = str(_ticks(src_in + src_dur, rate))
                if abs(speed - 1.0) > 1e-6:
                    ET.SubElement(c, "PlaybackSpeed").text = str(-speed if rev else speed)

                # 媒体
                media = ET.SubElement(root, "Media", {
                    "ObjectUID": media_uid, "ClassID": _CLASS_IDS["Media"], "Version": "28",
                })
                ET.SubElement(media, "FilePath").text = url or ""
                ET.SubElement(media, "Title").text = name
                src_el = ET.SubElement(root, "VideoMediaSource" if kind == "video" else "AudioMediaSource", {
                    "ObjectID": vms_id, "Version": "2",
                })
                ms = ET.SubElement(src_el, "MediaSource", {"Version": "4"})
                ET.SubElement(ms, "Media", {"ObjectURef": media_uid})
                mc = ET.SubElement(root, "MasterClip", {
                    "ObjectUID": mc_uid, "ClassID": _CLASS_IDS["MasterClip"], "Version": "11",
                })
                ET.SubElement(mc, "Name").text = name

    build_tracks("video", video_tracks, video_tg_id)
    build_tracks("audio", audio_tracks, audio_tg_id)

    # DataTrackGroup（空）
    dtg = ET.SubElement(root, "DataTrackGroup", {"ObjectID": data_tg_id, "ClassID": _CLASS_IDS["DataTrackGroup"], "Version": "1"})
    dtgi = ET.SubElement(dtg, "TrackGroup", {"Version": "1"})
    ET.SubElement(dtgi, "FrameRate").text = str(ticks_per_frame)
    ET.SubElement(dtgi, "NextTrackID").text = "1"

    # 标记（写在序列上）
    for mk in timeline.tracks.markers:
        st = int(round(mk.marked_range.start_time.value))
        mk_id = str(next_id); next_id += 1
        m = ET.SubElement(root, "Marker", {"ObjectID": mk_id, "Version": "3"})
        import json as _json
        payload = {"DVAMarker": {"mMarkerID": _uid(), "mStartTime": {"ticks": _ticks(st, rate)},
                                  "mType": "Comment", "mName": mk.name or "", "mComments": ""}}
        ET.SubElement(m, "DVAMarker").text = _json.dumps(payload, ensure_ascii=False)

    ET.indent(root, space="\t")
    text = '<?xml version="1.0" encoding="UTF-8" ?>\n' + ET.tostring(root, encoding="unicode") + "\n"
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    data = gzip.compress(text.encode("utf-8"), compresslevel=6, mtime=0)
    buf = bytearray(data)
    if len(buf) > 9:
        buf[9] = 19  # 与 Adobe 一致：gzip OS 字节 = 19
    out.write_bytes(bytes(buf))
