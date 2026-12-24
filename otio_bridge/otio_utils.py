"""OTIO 对象构造与读取的小工具。"""
from __future__ import annotations

from fractions import Fraction

import opentimelineio as otio

from .timecode import fps_fraction

RT = otio.opentime.RationalTime
TR = otio.opentime.TimeRange


def make_range(start_frames, duration_frames, rate) -> TR:
    r = float(fps_fraction(rate))
    return TR(RT(int(round(start_frames)), r), RT(int(round(duration_frames)), r))


def set_timeline_rate(timeline, rate):
    f = fps_fraction(rate)
    md = timeline.metadata.setdefault("otio_bridge", {})
    md["rate"] = f"{f.numerator}/{f.denominator}"


def timeline_rate(timeline) -> Fraction:
    """推断时间线帧率：显式 hint > 片段/轨道 rate > global_start_time > 30。"""
    md = timeline.metadata.get("otio_bridge")
    if hasattr(md, "get") and md.get("rate"):
        try:
            return fps_fraction(md["rate"])
        except Exception:
            pass
    for track in timeline.tracks:
        for item in track:
            sr = getattr(item, "source_range", None)
            if sr is not None and sr.duration.rate:
                return fps_fraction(sr.duration.rate)
            if isinstance(item, otio.schema.Transition):
                continue
    gst = timeline.global_start_time
    if gst is not None and gst.rate:
        return fps_fraction(gst.rate)
    return Fraction(30)


def item_duration(item) -> int:
    sr = item.source_range
    if sr is None:
        return 0
    return int(round(sr.duration.value))


def frames_at(rt, rate) -> int:
    """把任意 rate 的 RationalTime 换算成目标 rate 下的整数帧（混合帧率兼容）。"""
    if rt is None:
        return 0
    try:
        if rate and rt.rate and abs(float(rt.rate) - float(rate)) > 1e-6:
            return int(round(rt.rescaled_to(float(rate)).value))
    except Exception:
        pass
    try:
        return int(round(rt.value))
    except Exception:
        return 0


def item_duration_at(item, rate) -> int:
    """条目在时间线 rate 下的时长（帧）。兼容 source_range 使用其他帧率的片段。"""
    sr = getattr(item, "source_range", None)
    if sr is None:
        return 0
    return frames_at(sr.duration, rate)


def item_start_at(item, rate) -> int:
    sr = getattr(item, "source_range", None)
    if sr is None:
        return 0
    return frames_at(sr.start_time, rate)


def item_start(item) -> int:
    sr = item.source_range
    if sr is None:
        return 0
    return int(round(sr.start_time.value))


def clip_url(clip) -> str:
    if not isinstance(clip, otio.schema.Clip):
        return ""
    ref = clip.media_reference
    if ref is None:
        return ""
    url = getattr(ref, "target_url", "") or ""
    if url:
        return url
    # Clip.2 多引用
    try:
        if clip.active_media_reference_key:
            r = clip.media_references.get(clip.active_media_reference_key)
            if r is not None:
                return getattr(r, "target_url", "") or ""
    except Exception:
        pass
    return ""


def new_clip(name, *, rate, start=0, duration=0, url=None, media_kind="video", metadata=None):
    """构造 Clip。

    url 为 None/空 -> MissingReference（文字、字幕、占位）
    url 为字符串 -> ExternalReference
    """
    sr = make_range(start, duration, rate)
    if url:
        ref = otio.schema.ExternalReference(target_url=url)
        ref.metadata["otio_bridge"] = {"media_kind": media_kind}
    else:
        ref = otio.schema.MissingReference()
    clip = otio.schema.Clip(name=name or "", media_reference=ref, source_range=sr)
    if metadata:
        for k, v in metadata.items():
            clip.metadata[k] = v
    clip.metadata.setdefault("otio_bridge", {})["media_kind"] = media_kind
    return clip


def new_gap(duration, rate, name="Gap"):
    return otio.schema.Gap(name=name, source_range=make_range(0, duration, rate))


def new_track(name, kind="Video"):
    k = otio.schema.TrackKind.Audio if str(kind).lower().startswith("a") else otio.schema.TrackKind.Video
    return otio.schema.Track(name=name, kind=k)


def add_marker(target, name, start_frames, duration_frames, rate, comment=None):
    marker = otio.schema.Marker(
        name=name or "",
        marked_range=make_range(start_frames, duration_frames, rate),
    )
    if comment:
        marker.metadata["otio_bridge"] = {"comment": comment}
    target.markers.append(marker)
    return marker


def normalize_track_kind(track) -> str:
    return "audio" if track.kind == otio.schema.TrackKind.Audio else "video"


# ---------------------------------------------------------------------------
# 变速（含曲线变速）与导出报告
# ---------------------------------------------------------------------------

def _eff_bridge_meta(eff) -> dict:
    try:
        md = eff.metadata.get("otio_bridge")
    except Exception:  # noqa: BLE001
        return {}
    return md if hasattr(md, "get") else {}


def curve_value_at(keyframes, t):
    """分段线性插值：keyframes = [[time, value], ...]（秒），返回 t 处的 value。"""
    pts = sorted((float(a), float(b)) for a, b in keyframes)
    if not pts:
        return None
    if t <= pts[0][0]:
        return pts[0][1]
    if t >= pts[-1][0]:
        return pts[-1][1]
    for (t1, v1), (t2, v2) in zip(pts, pts[1:]):
        if t1 <= t <= t2:
            if t2 <= t1:
                return v2
            return v1 + (t - t1) / (t2 - t1) * (v2 - v1)
    return pts[-1][1]


def curve_time_at_value(keyframes, value):
    """分段线性反查（假定单调）：返回 value 对应的曲线时间。"""
    pts = sorted((float(a), float(b)) for a, b in keyframes)
    if not pts:
        return None
    if value <= min(p[1] for p in pts):
        return pts[0][0]
    if value >= max(p[1] for p in pts):
        return pts[-1][0]
    for (t1, v1), (t2, v2) in zip(pts, pts[1:]):
        lo, hi = (v1, v2) if v1 <= v2 else (v2, v1)
        if lo <= value <= hi:
            if abs(v2 - v1) < 1e-12:
                return t1
            return t1 + (value - v1) / (v2 - v1) * (t2 - t1)
    return pts[-1][0]


def effect_speed_curve(eff):
    """从效果 metadata 里取变速曲线，归一化成 {"keyframes": [[秒, 秒]...], ...}。

    支持三种来源：
      - 本工具写入的 ``metadata.otio_bridge.speed_curve``；
      - DaVinci Resolve 原生 OTIO 的 ``TimeEffect.1`` + ``metadata.Resolve_OTIO["Key Frames"]``；
    """
    md = getattr(eff, "metadata", None)
    if md is None or not hasattr(md, "get"):
        return None
    ob = md.get("otio_bridge")
    if ob is not None and hasattr(ob, "get") and ob.get("speed_curve"):
        c = ob["speed_curve"]
        kfs = []
        for k in c.get("keyframes") or []:
            try:
                kfs.append([float(k[0]), float(k[1])])
            except (TypeError, ValueError, IndexError):
                continue
        if kfs:
            ratio = c.get("speed_ratio")
            ls = c.get("local_start")
            return {
                "keyframes": kfs,
                "speed_ratio": float(ratio) if ratio is not None else None,
                "source": str(c.get("source") or "otio_bridge"),
                "local_start": float(ls) if ls is not None else None,
            }
    for ns in ("Resolve_OTIO", "resolve_otio"):
        v = md.get(ns)
        if v is None or not hasattr(v, "get"):
            continue
        raw = v.get("Key Frames")
        if not raw:
            continue
        kfs = []
        for k in raw:
            try:
                kfs.append([float(k[0]), float(k[1])])
            except (TypeError, ValueError, IndexError):
                continue
        if kfs:
            ratio = v.get("Speed Ratio")
            return {
                "keyframes": kfs,
                "speed_ratio": float(ratio) if ratio is not None else None,
                "source": "Resolve_OTIO",
                "local_start": None,
            }
    return None


def make_speed_curve_effect(name="Speed", effect_name="time_remap", keyframes=None,
                            speed_ratio=None, source="", local_start=None, extra=None):
    """构造曲线变速效果（OTIO 没有原生曲线变速，用 TimeEffect + metadata 承载）。"""
    eff = otio.schema.TimeEffect(name=name, effect_name=effect_name)
    curve = {
        "variable": True,
        "keyframes": [[float(t), float(v)] for t, v in (keyframes or [])],
        "speed_ratio": float(speed_ratio) if speed_ratio is not None else None,
        "source": str(source or ""),
        "local_start": float(local_start) if local_start is not None else None,
    }
    eff.metadata["otio_bridge"] = {"speed_curve": curve}
    if extra:
        for k, v in extra.items():
            eff.metadata[k] = v
    return eff


def clip_speed(clip):
    """返回片段的变速信息：

    ``{"kind": "constant"|"freeze"|"curve", "scalar": float|None, "reverse": bool,
       "curve": dict|None, "effect": effect}``；没有变速返回 None。
    """
    curve_eff = None
    for eff in getattr(clip, "effects", None) or []:
        if isinstance(eff, otio.schema.FreezeFrame):
            meta = _eff_bridge_meta(eff)
            return {"kind": "freeze", "scalar": 0.0, "reverse": bool(meta.get("reverse")),
                    "curve": None, "effect": eff}
        if isinstance(eff, otio.schema.LinearTimeWarp):
            scalar = float(eff.time_scalar or 0.0)
            meta = _eff_bridge_meta(eff)
            reverse = scalar < 0 or bool(meta.get("reverse"))
            return {"kind": "constant", "scalar": abs(scalar), "reverse": reverse,
                    "curve": None, "effect": eff}
        if effect_speed_curve(eff) is not None:
            curve_eff = eff
    if curve_eff is not None:
        return {"kind": "curve", "scalar": None, "reverse": False,
                "curve": effect_speed_curve(curve_eff), "effect": curve_eff}
    return None


def clip_playback_seconds(clip) -> float:
    sr = getattr(clip, "source_range", None)
    if sr is None or not sr.duration.rate:
        return 0.0
    return float(sr.duration.value) / float(sr.duration.rate)


def curve_average_speed(curve, local_start, duration_seconds):
    """曲线在 [local_start, local_start+duration] 上的平均倍率（源跨度 ÷ 播放时长）。"""
    kfs = (curve or {}).get("keyframes") or []
    if len(kfs) < 2 or duration_seconds <= 0:
        return None
    t0 = float(local_start or 0.0)
    v0 = curve_value_at(kfs, t0)
    v1 = curve_value_at(kfs, t0 + duration_seconds)
    if v0 is None or v1 is None:
        return None
    return (v1 - v0) / float(duration_seconds)


def export_report(timeline, fmt: str) -> dict:
    """取得（或新建）某写出格式的丢弃报告 ``metadata.otio_bridge.<fmt>_export``。"""
    ob = timeline.metadata.setdefault("otio_bridge", {})
    key = f"{fmt}_export"
    rep = ob.get(key)
    if rep is None or not hasattr(rep, "get"):
        rep = {"dropped": [], "dropped_count": 0}
        ob[key] = rep
    return rep


def report_drop(report: dict, kind: str, name: str, reason: str = "", limit: int = 50):
    """往丢弃报告里记一条（超过 limit 只计数）。"""
    report["dropped_count"] = int(report.get("dropped_count", 0) or 0) + 1
    dropped = report.get("dropped")
    if dropped is None:
        return
    if len(dropped) < limit:
        entry = {"kind": str(kind), "name": str(name or "(未命名)")}
        if reason:
            entry["reason"] = str(reason)
        dropped.append(entry)


def collect_export_reports(timeline) -> dict:
    """把时间线 metadata 里所有 ``*_export`` 报告取出来（普通 dict）。"""
    ob = timeline.metadata.get("otio_bridge")
    out = {}
    if ob is None or not hasattr(ob, "items"):
        return out
    for k, v in ob.items():
        if str(k).endswith("_export") and hasattr(v, "get"):
            out[str(k)] = {
                "dropped_count": int(v.get("dropped_count", 0) or 0),
                "dropped": [dict(x) if hasattr(x, "items") else x for x in (v.get("dropped") or [])],
            }
    return out


# ---------------------------------------------------------------------------
# 实验性近似转换
# ---------------------------------------------------------------------------

def _replace_effect(clip, old, new):
    effects = list(clip.effects or [])
    for i, eff in enumerate(effects):
        if eff is old:
            clip.effects[i] = new
            return True
    clip.effects.append(new)
    return False


def _available_source_seconds(clip):
    """媒体引用的可用时长（秒）；未知返回 None。"""
    try:
        ref = clip.media_reference
    except Exception:  # noqa: BLE001
        return None
    ar = getattr(ref, "available_range", None)
    if ar is None or not ar.duration.rate:
        return None
    return float(ar.duration.value) / float(ar.duration.rate)


def approx_constant_speed(timeline, min_speed=0.1, max_speed=100.0) -> list[dict]:
    """实验性近似：把变速曲线 / 冻结帧换成常量变速（LinearTimeWarp）。

    - 曲线变速：取片段播放区间上的平均倍率（源跨度 ÷ 播放时长），夹到 [min_speed, max_speed]；
    - 冻结帧：换成最低倍率 min_speed（素材长度不够时保留冻结帧，由目标自行丢弃）。

    返回警告列表（每条含 kind / name / reason），并把原效果信息记到新效果的
    ``metadata.otio_bridge.approx_from``。
    """
    warnings: list[dict] = []
    for clip in timeline.find_children(otio.schema.Clip):
        info = clip_speed(clip)
        if info is None or info["kind"] == "constant":
            continue
        eff = info["effect"]
        dur = clip_playback_seconds(clip)
        if info["kind"] == "curve":
            curve = info["curve"]
            local_start = curve.get("local_start")
            if local_start is None and clip.source_range is not None:
                sr = clip.source_range
                src_sec = float(sr.start_time.value) / float(sr.start_time.rate or 1)
                local_start = curve_time_at_value(curve["keyframes"], src_sec)
            avg = curve_average_speed(curve, local_start, dur)
            if avg is None or avg <= 0:
                avg = float(curve.get("speed_ratio") or 1.0)
            scalar = min(max(abs(avg), min_speed), max_speed)
            new = otio.schema.LinearTimeWarp(name="Speed", time_scalar=scalar)
            new.metadata["otio_bridge"] = {
                "speed": scalar, "reverse": False, "source": "approx_speed_curve",
                "approx_from": "curve",
            }
            _replace_effect(clip, eff, new)
            warnings.append({
                "kind": "speed_curve", "name": clip.name or "",
                "reason": f"变速曲线近似为常量 {scalar:.4f}x（实验性近似，偏差随曲线起伏）",
            })
        else:  # freeze
            avail = _available_source_seconds(clip)
            need = dur * min_speed
            if avail is not None and need > avail + 1e-6:
                warnings.append({
                    "kind": "freeze", "name": clip.name or "",
                    "reason": f"冻结帧无法近似为 {min_speed}x 慢放（素材可用 {avail:.3f}s < 需要 {need:.3f}s），保持冻结帧",
                })
                continue
            scalar = min_speed
            new = otio.schema.LinearTimeWarp(name="Speed", time_scalar=scalar)
            new.metadata["otio_bridge"] = {
                "speed": scalar, "reverse": False, "source": "approx_freeze",
                "approx_from": "freeze",
            }
            _replace_effect(clip, eff, new)
            warnings.append({
                "kind": "freeze", "name": clip.name or "",
                "reason": f"冻结帧近似为 {scalar}x 慢放（实验性近似，画面由静帧变为慢动作）",
            })
    return warnings


def _clip_covering(track, frame):
    """返回轨道上覆盖 frame 的第一个 Clip 及它在轨道上的起始帧。"""
    cur = 0
    for item in track:
        if isinstance(item, otio.schema.Transition):
            continue
        sr = getattr(item, "source_range", None)
        dur = int(round(sr.duration.value)) if sr is not None else 0
        if isinstance(item, otio.schema.Clip) and cur <= frame < cur + max(dur, 1):
            return item, cur
        cur += dur
    return None


def _marker_to_clip(clip, clip_start_frame, marker):
    """把轨道/时间线标记换算成片段（源时间）上的标记。"""
    mr = marker.marked_range
    m_rate = float(mr.start_time.rate or 1)
    m_start = float(mr.start_time.value) / m_rate
    m_dur = float(mr.duration.value) / m_rate
    sr = clip.source_range
    c_rate = float(sr.start_time.rate or 1) if sr is not None else m_rate
    c_start = float(sr.start_time.value) / c_rate if sr is not None else 0.0
    c_dur = float(sr.duration.value) / c_rate if sr is not None else 0.0
    rel = max(0.0, m_start - clip_start_frame / m_rate)
    dur = max(0.0, min(m_dur, c_dur - rel))
    new = otio.schema.Marker(
        name=marker.name or "",
        marked_range=otio.opentime.TimeRange(
            otio.opentime.RationalTime((c_start + rel) * c_rate, c_rate),
            otio.opentime.RationalTime(dur * c_rate, c_rate),
        ),
        color=getattr(marker, "color", None) or otio.schema.MarkerColor.RED,
    )
    try:
        if marker.metadata:
            for k, v in marker.metadata.items():
                new.metadata[k] = v
    except Exception:  # noqa: BLE001
        pass
    new.metadata.setdefault("otio_bridge", {})["approx_from"] = "timeline_marker"
    clip.markers.append(new)


def move_timeline_markers_to_clips(timeline) -> list[dict]:
    """实验性近似：把 Stack / Track 上的标记落到覆盖该时刻的片段上（目标只支持 Clip 标记时用）。

    找不到覆盖片段的标记保持原位（由目标丢弃并记警告）。返回警告列表。
    """
    warnings: list[dict] = []
    stack = timeline.tracks
    for mk in list(stack.markers):
        frame = int(round(mk.marked_range.start_time.value))
        hit = None
        for track in timeline.tracks:
            hit = _clip_covering(track, frame)
            if hit is not None:
                break
        if hit is None:
            warnings.append({"kind": "marker", "name": mk.name or "",
                             "reason": "时间线标记找不到覆盖该时刻的片段，保持原位"})
            continue
        clip, start = hit
        _marker_to_clip(clip, start, mk)
        stack.markers.remove(mk)
        warnings.append({"kind": "marker", "name": mk.name or "",
                         "reason": f"时间线标记已落到片段「{clip.name or ''}」上（实验性近似）"})
    for track in timeline.tracks:
        for mk in list(track.markers):
            frame = int(round(mk.marked_range.start_time.value))
            hit = _clip_covering(track, frame)
            if hit is None:
                warnings.append({"kind": "marker", "name": mk.name or "",
                                 "reason": "轨道标记找不到覆盖该时刻的片段，保持原位"})
                continue
            clip, start = hit
            _marker_to_clip(clip, start, mk)
            track.markers.remove(mk)
            warnings.append({"kind": "marker", "name": mk.name or "",
                             "reason": f"轨道标记已落到片段「{clip.name or ''}」上（实验性近似）"})
    return warnings
