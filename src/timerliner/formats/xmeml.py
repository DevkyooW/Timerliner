"""FCP7 XML / Premiere Pro XML / DaVinci Resolve XML（xmeml）与 OTIO 互转。

来源软件（自动识别或 ``--xml-source`` 手动指定）决定按哪套软件的特性解析：

- **Premiere Pro**：``pproTicksIn/Out`` 精确源入出点、``Time Remap`` 变速、``<link>`` 链接组
- **DaVinci Resolve**：``Speed`` / ``Time Remap``（graphdict 曲线）变速、序列 ``<comment>``、
  转场后片段的 ``<in>`` 写在转场起点（读入时按切点补上入偏移）
- **Final Cut Pro 7**：``Timeremap`` 变速、``<transitionitem>`` 转场

能对应到 OTIO 原生表达的内容会被映射（无损）：

- 常量变速 → ``otio.schema.LinearTimeWarp``；冻结帧 → ``FreezeFrame``；
  变速曲线（graphdict / speed 关键帧）→ ``TimeEffect`` + ``metadata.otio_bridge.speed_curve``；
  也可从 ``in/out`` 与 ``start/end`` 的比例推断（Premiere 导出如此）。
- 转场 ``<transitionitem>`` → ``otio.schema.Transition``（叠化类为 SMPTE_Dissolve，其余 Custom），
  前一个条目可以是留白（Resolve 会写「留白 + 转场 + 片段」）。
- 序列时间码 → ``Timeline.global_start_time``；素材 ``<file>`` 的完整时长 / 帧率 / 时间码 →
  媒体引用 ``available_range``；轨道 ``<enabled>`` / ``<locked>``、片段 ``<enabled>`` → OTIO 对应字段。
- 变速片段的源入点：graphdict 的 ``in/out`` 是曲线时间，源时间 = 曲线在该处的值。

没有 OTIO 原生表达的内容不丢弃，而是原样挂在 metadata 上（``metadata.xmeml.filter`` /
``transition.metadata.xmeml.raw`` 等），写回 xmeml 时原样输出（无损往返）；写不支持的格式时
由各写出端丢弃并记入 ``timeline.metadata["otio_bridge"]["<fmt>_export"]``。
导入报告在 ``timeline.metadata["otio_bridge"]["xmeml_import"]``（mapped / dropped）。
写出时按时间线记录来源软件的风格回写（Premiere 风格 Time Remap + pproTicks，
FCP7/Resolve 风格 Timeremap；Resolve 写 xmeml version=5）；用户显式指定 ``--xml-source``
时变速滤镜按指定风格重写，不走原样输出。
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import opentimelineio as otio

from ..pathspec import basename
from ..otio_utils import (
    add_marker,
    clip_speed,
    clip_url,
    curve_time_at_value,
    curve_value_at,
    export_report,
    item_duration_at,
    item_start_at,
    make_speed_curve_effect,
    new_clip,
    new_gap,
    new_track,
    report_drop,
    set_timeline_rate,
    timeline_rate,
)
from ..timecode import format_timecode, fps_fraction, is_drop_frame_rate, nominal_fps, parse_timecode
from .base import Options
from .passthrough import el_to_obj, obj_to_el

# Premiere Pro 的 ticks：每秒 254016000000（705600000 * 360）
TICKS_PER_SECOND = 254016000000.0

_SPEED_EFFECT_HINTS = (
    "timeremap", "time remap", "time remapping", "timeremapping",
    "speed", "retime", "rate stretch", "变速", "时间重映射", "速度",
)
_SPEED_PARAM_HINTS = (
    "speed", "speedpercent", "clip speed", "playback speed", "rate",
    "变速", "速度",
)
_DISSOLVE_HINTS = ("dissolve", "叠化", "溶解", "crossfade", "cross fade")

_DROPPED_LIMIT = 50


# ---------------------------------------------------------------------------
# 基础解析辅助
# ---------------------------------------------------------------------------

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _first(el, name):
    if el is None:
        return None
    for c in list(el):
        if _local(c.tag) == name:
            return c
    return None


def _children(el, name):
    if el is None:
        return []
    return [c for c in list(el) if _local(c.tag) == name]


def _text(el, name, default=""):
    node = _first(el, name) if el is not None else None
    if node is None or node.text is None:
        return default
    return node.text.strip()


def _find_all(el, name):
    return [c for c in el.iter() if _local(c.tag) == name]


def _num(text):
    """从任意文本（'200'、'200.0'、'200%'、'-50'、'1,5'）里取一个数字，取不到返回 None。"""
    if text is None:
        return None
    s = str(text).strip().replace(",", ".")
    if not s:
        return None
    m = re.search(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def _rate_from_node(rate_el, default=25.0):
    if rate_el is None:
        return fps_fraction(default)
    tb = _text(rate_el, "timebase", "")
    ntsc = _text(rate_el, "ntsc", "FALSE").upper() == "TRUE"
    if not tb:
        return fps_fraction(default)
    try:
        num = int(float(tb))
    except ValueError:
        return fps_fraction(default)
    if ntsc and num in (24, 30, 60):
        return Fraction(num * 1000, 1001)
    return Fraction(num)


def _read_links(ci) -> list[dict]:
    links = []
    for link in _children(ci, "link"):
        entry = {}
        for k in ("linkclipref", "mediatype", "trackindex", "clipindex", "groupindex"):
            v = _text(link, k, "")
            if v:
                entry[k] = v
        if entry:
            links.append(entry)
    return links


# ---------------------------------------------------------------------------
# 变速识别（xmeml 的 filter / effect / parameter）
# ---------------------------------------------------------------------------

def _is_speed_effect(effect) -> bool:
    blob = f"{_text(effect, 'name', '')} {_text(effect, 'effectid', '')}".lower()
    return any(h in blob for h in _SPEED_EFFECT_HINTS)


def _param_value(parameter):
    """取参数值。返回 {"value": float} / {"variable": True, "values": [...]} / None。"""
    val = _num(_text(parameter, "value", ""))
    keyframes = _children(parameter, "keyframe")
    if keyframes:
        vals = []
        for kf in keyframes:
            v = _num(_text(kf, "value", ""))
            if v is not None:
                vals.append(v)
        if vals and len(set(round(v, 6) for v in vals)) > 1:
            return {"variable": True, "values": vals}
        if vals and val is None:
            val = vals[0]
    if val is None:
        return None
    return {"value": val}


def _read_speed_effect(effect):
    """读取一个 filter/effect 里的变速。没有变速参数返回 None。"""
    if not _is_speed_effect(effect):
        return None
    speed = None
    reverse = False
    variable = False
    for p in _children(effect, "parameter"):
        pid = _text(p, "parameterid", "").lower()
        pname = _text(p, "name", "").lower()
        key = f"{pid} {pname}"
        if "reverse" in key:
            reverse = _text(p, "value", "FALSE").strip().upper() in ("TRUE", "1", "YES")
            continue
        # Resolve 的 Time Remap 会带 variablespeed / frameblending / graphdict 这些标志与曲线参数，
        # 它们的 key 里也含 "speed"，不能当成速度值读（否则 96.8749 会被 variablespeed=1 覆盖成 0.01）。
        if "variablespeed" in pid.replace("_", "") or "variable speed" in key:
            variable = _text(p, "value", "0").strip().upper() in ("TRUE", "1", "YES")
            continue
        if "graphdict" in pid or "frameblend" in pid.replace("_", "") or "speedkf" in pid:
            # 曲线：多个不同 value 的关键帧 = 变速曲线
            if "graphdict" in pid:
                res = _param_value(p)
                if res is not None and res.get("variable"):
                    variable = True
            continue
        if not any(h in key for h in _SPEED_PARAM_HINTS):
            continue
        res = _param_value(p)
        if res is None:
            continue
        if res.get("variable"):
            return {"variable": True}
        if speed is None or "speed" in pid or "speed" in pname:
            speed = res["value"]
    if variable:
        return {"variable": True}
    if speed is None:
        return None
    scalar = speed / 100.0  # FCP7 / Premiere 的 speed 参数是百分比（100 = 1x）
    if scalar < 0:
        scalar = abs(scalar)
        reverse = True
    return {
        "scalar": scalar,
        "reverse": reverse,
        "source": _text(effect, "name", "") or _text(effect, "effectid", "") or "speed",
    }


def _read_direct_speed(ci):
    """非标准的直接 <speed> 元素：>10 当作百分比，<=10 当作倍率。"""
    sp_el = _first(ci, "speed")
    if sp_el is None:
        return None
    raw = sp_el.text if (sp_el.text and sp_el.text.strip()) else _text(sp_el, "value", "")
    v = _num(raw)
    if v is None:
        return None
    reverse = v < 0
    v = abs(v)
    scalar = v / 100.0 if v > 10 else v
    return {"scalar": scalar, "reverse": reverse, "source": "speed element"}


def _infer_speed(dur, in_f, out_f, clip_rate, timeline_rate):
    """无显式变速参数时，用源入出点跨度 / 时间线时长推断常量变速（Premiere 常见）。"""
    if dur <= 0 or in_f is None or out_f is None:
        return None
    src_span = float(out_f) - float(in_f)
    expected = float(dur) * float(clip_rate) / float(timeline_rate)
    if src_span <= 0 or expected <= 0:
        return None
    ratio = src_span / expected
    if 0.01 <= ratio <= 100 and abs(ratio - 1.0) > 0.02:
        return {"scalar": ratio, "reverse": False, "source": "in/out ratio"}
    return None


# ---------------------------------------------------------------------------
# 读取
# ---------------------------------------------------------------------------

def _report_append(report: dict, kind: str, name: str, reason: str = ""):
    report["dropped_count"] = int(report.get("dropped_count", 0)) + 1
    if len(report["dropped"]) < _DROPPED_LIMIT:
        entry = {"kind": kind, "name": name or "(未命名)"}
        if reason:
            entry["reason"] = reason
        report["dropped"].append(entry)


def _resolve_app(path, opts: Options | None) -> str:
    """按 --xml-source 手动指定优先，否则按文件内容自动识别来源软件。"""
    sel = str(getattr(opts, "xml_source", "auto") or "auto").lower()
    if sel in ("premiere", "resolve", "fcp7"):
        return sel
    try:
        from .detect import detect_file
        det = detect_file(path)
        app = det.get("app") or ""
        if app in ("premiere", "resolve", "fcp7"):
            return app
    except Exception:
        pass
    return "generic"


def _file_info(f) -> dict:
    """解析 <file> 元素：路径、名称、完整时长（帧）、帧率、时间码。"""
    info = {
        "pathurl": _text(f, "pathurl", ""),
        "name": _text(f, "name", ""),
        "duration": None,
        "rate": None,
        "timecode_frame": None,
        "timecode_string": "",
    }
    dur = _num(_text(f, "duration", ""))
    if dur:
        info["duration"] = int(round(dur))
    r = _first(f, "rate")
    if r is not None and _text(r, "timebase", ""):
        info["rate"] = _rate_from_node(r, 25.0)
    tc = _first(f, "timecode")
    if tc is not None:
        info["timecode_string"] = _text(tc, "string", "")
        fr = _num(_text(tc, "frame", ""))
        if fr is not None:
            info["timecode_frame"] = int(round(fr))
        elif info["timecode_string"] and info["rate"]:
            try:
                info["timecode_frame"] = parse_timecode(info["timecode_string"], info["rate"])
            except ValueError:
                info["timecode_frame"] = None
    return info


def _graphdict_curve(effect, clip_rate):
    """从 Time Remap 的 graphdict 参数取变速曲线：([[曲线时间秒, 源时间秒], ...], speed 百分比/100)。"""
    kfs = []
    ratio = None
    for p in _children(effect, "parameter"):
        pid = _text(p, "parameterid", "").lower()
        if "graphdict" in pid:
            for kf in _children(p, "keyframe"):
                when = _num(_text(kf, "when", ""))
                val = _num(_text(kf, "value", ""))
                if when is None or val is None:
                    continue
                kfs.append([when / float(clip_rate), val / float(clip_rate)])
        elif pid == "speed":
            v = _num(_text(p, "value", ""))
            if v is not None:
                ratio = v / 100.0
    return kfs, ratio


def _speed_keyframes_curve(effect, clip_rate):
    """speed 参数带关键帧（when → 速度百分比，FCP7 / Premiere 写法）时，积分成
    [[片段内时间秒, 相对源入点的源时间偏移秒], ...]。"""
    pts = []
    for p in _children(effect, "parameter"):
        pid = _text(p, "parameterid", "").lower()
        if "speed" not in pid or "variablespeed" in pid or "speedkf" in pid:
            continue
        for kf in _children(p, "keyframe"):
            when = _num(_text(kf, "when", ""))
            val = _num(_text(kf, "value", ""))
            if when is None or val is None:
                continue
            pts.append((when / float(clip_rate), val / 100.0))
    if len(pts) < 2:
        return []
    pts.sort()
    out = [[0.0, 0.0]]
    v = 0.0
    t_prev, s_prev = 0.0, pts[0][1]
    for t, s in pts:
        if t > t_prev:
            v += (s_prev + s) / 2.0 * (t - t_prev)
            out.append([t, v])
        t_prev, s_prev = t, s
    # 末尾按最后一个速度外推（保证片段超出最后一个关键帧时仍能算源跨度）
    out.append([t_prev + 36000.0, v + 36000.0 * s_prev])
    return out


def _read_clip(ci, kind: str, rate, report: dict, app: str, file_map: dict | None = None,
               dur_override: int | None = None, handle_shift: int = 0):
    """读一个 <clipitem>。

    ``handle_shift``：Resolve 的 xmeml 把「转场后片段」的 ``<in>`` 写在转场起点（比切点早
    入偏移那么多帧），而它自己的 FCPXML / OTIO 导出把源入点写在切点。读入 OTIO 时按切点
    约定补上这个偏移（只对 Resolve 来源），写回 xmeml 时再减回去。
    """
    start = int(float(_text(ci, "start", "0") or 0))
    end = int(float(_text(ci, "end", str(start)) or start))
    dur = max(0, end - start)
    if dur_override is not None and dur_override > 0:
        dur = int(dur_override)

    clip_rate = _rate_from_node(_first(ci, "rate"), float(rate))

    in_raw = _num(_text(ci, "in", "")) if _first(ci, "in") is not None else None
    out_raw = _num(_text(ci, "out", "")) if _first(ci, "out") is not None else None
    in_f = in_raw
    out_f = out_raw

    # Premiere 的 pproTicksIn/Out 比整数帧更精确；只有两者都在时才用 ticks（避免单边 ticks 与 <in>/<out> 混算）
    ticks_in = _num(_text(ci, "pproTicksIn", ""))
    ticks_out = _num(_text(ci, "pproTicksOut", ""))
    if ticks_in is not None and ticks_out is not None:
        in_f = ticks_in / TICKS_PER_SECOND * float(clip_rate)
        out_f = ticks_out / TICKS_PER_SECOND * float(clip_rate)
        report["mapped"]["ppro_ticks"] += 1
    elif in_f is None and ticks_in is not None:
        in_f = ticks_in / TICKS_PER_SECOND * float(clip_rate)
        report["mapped"]["ppro_ticks"] += 1
    if in_f is None:
        in_f = 0.0

    # 1) 滤镜：变速（常量 / 曲线）映射成 OTIO 变速效果；其余滤镜保留为 Effect + 原始 filter。
    #    plan 按原文档顺序记录，生成效果时保持滤镜顺序（写回 xmeml 时滤镜顺序不变）。
    speed = None     # {"scalar", "reverse", "source", "filter"}
    curve = None     # {"keyframes", "speed_ratio", "filter", "mode"}
    plan: list = []  # [("other"|"speed"|"curve", filter_element, info)]
    for flt in _children(ci, "filter"):
        effs = _children(flt, "effect")
        info = None
        eff_el = None
        for eff in effs:
            r = _read_speed_effect(eff)
            if r is not None:
                info, eff_el = r, eff
                break
        if info is None:
            plan.append(("other", flt, None))
            continue
        if info.get("variable"):
            kfs, ratio = _graphdict_curve(eff_el, clip_rate) if eff_el is not None else ([], None)
            mode = "graphdict"
            if not kfs and eff_el is not None:
                # FCP7 / Premiere 写法：speed 参数带关键帧（when → 速度百分比）
                kfs = _speed_keyframes_curve(eff_el, clip_rate)
                mode = "speed_keyframes"
            if kfs and curve is None:
                curve = {"keyframes": kfs, "speed_ratio": ratio, "filter": flt, "mode": mode}
                plan.append(("curve", flt, None))
            else:
                plan.append(("other", flt, None))   # 关键帧无法还原的曲线：保留为普通滤镜
            continue
        if speed is None:
            speed = dict(info)
            speed["filter"] = flt
            plan.append(("speed", flt, info))
        else:
            plan.append(("other", flt, None))

    # 2) 直接的 <speed> 元素
    if speed is None and curve is None:
        speed = _read_direct_speed(ci)

    # 3) 用源入出点比例推断（Premiere 常把变速体现在 in/out 与 start/end 的差上）
    if speed is None and curve is None:
        speed = _infer_speed(dur, in_f, out_f, clip_rate, rate)

    # 源入出点按片段自身 rate 读取；OTIO 片段 source_range 用时间线 rate 表示，需要换算
    try:
        src_scale = float(rate) / float(clip_rate) if clip_rate else 1.0
    except ZeroDivisionError:
        src_scale = 1.0
    if abs(src_scale - 1.0) > 1e-9:
        report["mapped"]["rate_rescaled"] = int(report["mapped"].get("rate_rescaled", 0)) + 1
    in_frames = float(in_f) * src_scale + float(handle_shift)
    out_frames = (float(out_f) * src_scale + float(handle_shift)) if out_f is not None else in_frames + dur

    curve_local_start = None
    if curve is not None:
        if curve.get("mode") == "speed_keyframes":
            # speed 关键帧：曲线从片段起点算起，in/out 就是源入出点（不按曲线换算）
            curve_local_start = 0.0
        else:
            # graphdict：xmeml 的 in/out 是「曲线时间」（when），源时间 = 曲线在该处的值
            curve_local_start = float(in_f) / float(clip_rate) + float(handle_shift) / float(rate)
            src_sec = curve_value_at(curve["keyframes"], curve_local_start)
            if src_sec is not None:
                in_frames = float(src_sec) * float(rate)
                out_frames = in_frames + dur
        report["mapped"]["speed_curve"] = int(report["mapped"].get("speed_curve", 0)) + 1
    if handle_shift:
        report["mapped"]["transition_handle_shift"] = int(report["mapped"].get("transition_handle_shift", 0)) + 1

    url, file_name = _file_url(ci, file_map or {})
    name = _text(ci, "name", "") or file_name or ""

    meta = {
        "xmeml": {
            "media_type": kind,
            "in": in_f,
            "out": out_f if out_f is not None else in_f + dur,
            "rate": float(clip_rate),
            "handle_shift": int(handle_shift),
        }
    }
    # 素材完整时长（file/duration，单位=素材帧率）：素材重链时用于按帧数匹配
    fnode = _first(ci, "file")
    fmeta = None
    if fnode is not None:
        fid = fnode.get("id")
        fmeta = (file_map or {}).get(fid) if fid else None
        if fmeta is None and (_text(fnode, "pathurl", "") or _text(fnode, "name", "")):
            fmeta = _file_info(fnode)
    if fmeta and fmeta.get("duration"):
        meta["xmeml"]["file_duration"] = int(fmeta["duration"])
    ci_id = ci.get("id")
    if ci_id:
        meta["xmeml"]["clipitem_id"] = ci_id
    comments = _text(ci, "comments", "")
    if comments:
        meta["xmeml"]["comments"] = comments
    cmode = _text(ci, "compositemode", "")
    if cmode:
        meta["xmeml"]["compositemode"] = cmode
    st_el = _first(ci, "sourcetrack")
    if st_el is not None:
        meta["xmeml"]["sourcetrack"] = {
            "mediatype": _text(st_el, "mediatype", ""),
            "track": _text(st_el, "track", ""),
        }

    links = _read_links(ci)
    if links:
        meta["xmeml"]["links"] = links
        report["mapped"]["links"] += 1

    if speed is not None:
        scalar = float(speed["scalar"])
        reverse = bool(speed.get("reverse"))
        if scalar < 0:
            scalar = abs(scalar)
            reverse = True
        meta["xmeml"]["speed"] = scalar
        if reverse:
            meta["xmeml"]["reverse"] = True
        meta["xmeml"]["speed_source"] = speed.get("source", "")
    if curve is not None:
        meta["xmeml"]["speed_curve"] = True

    clip = new_clip(
        name, rate=rate, start=in_frames, duration=dur, url=url,
        media_kind=kind, metadata=meta,
    )
    if abs(in_frames - round(in_frames)) > 1e-6 and clip.source_range is not None:
        # 变速片段的源入点可以是小数帧（Resolve 自己也写 393.5）
        clip.source_range = otio.opentime.TimeRange(
            otio.opentime.RationalTime(float(in_frames), float(rate)),
            clip.source_range.duration,
        )
    if _text(ci, "enabled", "TRUE").strip().upper() in ("FALSE", "0", "NO"):
        clip.enabled = False

    # 媒体引用的 available_range（素材完整时长 + 起始时间码）
    ref = clip.media_reference
    if fmeta and fmeta.get("duration") and ref is not None:
        frate = float(fmeta.get("rate") or clip_rate)
        try:
            ref.available_range = otio.opentime.TimeRange(
                otio.opentime.RationalTime(float(fmeta.get("timecode_frame") or 0), frate),
                otio.opentime.RationalTime(float(fmeta["duration"]), frate),
            )
            if fmeta.get("name"):
                ref.name = str(fmeta["name"])
            report["mapped"]["available_range"] = int(report["mapped"].get("available_range", 0)) + 1
        except Exception:  # noqa: BLE001
            pass

    def _make_speed_eff(info, raw_filter):
        scalar = float(info["scalar"])
        reverse = bool(info.get("reverse"))
        if scalar < 0:
            scalar = abs(scalar)
            reverse = True
        if scalar == 0:
            eff = otio.schema.FreezeFrame(name="Speed")
            report["mapped"]["freeze"] += 1
        else:
            eff = otio.schema.LinearTimeWarp(name="Speed", time_scalar=scalar)
            report["mapped"]["speed"] += 1
        eff.metadata["otio_bridge"] = {
            "speed": scalar,
            "reverse": reverse,
            "source": info.get("source", ""),
        }
        if raw_filter is not None:
            eff.metadata["xmeml"] = {"filter": raw_filter, "rate": float(clip_rate)}
        return eff

    # 按原文档顺序生成效果：变速（常量 / 曲线）+ 其余滤镜（保留为 Effect + 原始 filter）
    has_speed_eff = False
    for kind, flt, info in plan:
        if kind == "curve":
            eff = make_speed_curve_effect(
                name="Speed", effect_name="timeremap",
                keyframes=curve["keyframes"], speed_ratio=curve.get("speed_ratio"),
                source="xmeml", local_start=curve_local_start,
                extra={"xmeml": {"filter": el_to_obj(flt), "rate": float(clip_rate),
                                 "mode": curve.get("mode") or "graphdict"}},
            )
            has_speed_eff = True
        elif kind == "speed":
            eff = _make_speed_eff(info, el_to_obj(flt))
            has_speed_eff = True
        else:
            eff_el = _first(flt, "effect")
            ename = _text(eff_el, "name", "") if eff_el is not None else ""
            eid = _text(eff_el, "effectid", "") if eff_el is not None else ""
            eff = otio.schema.Effect(name=ename or eid or "filter", effect_name=eid or ename or "filter")
            eff.metadata["xmeml"] = {"filter": el_to_obj(flt)}
            report["mapped"]["filters"] = int(report["mapped"].get("filters", 0)) + 1
        clip.effects.append(eff)
    # 直接 <speed> 元素 / in-out 比例推断出来的变速：没有原始 filter
    if speed is not None and not has_speed_eff:
        clip.effects.append(_make_speed_eff(speed, None))
    return clip, int(round(dur))


def _make_transition(ti, cut_frame: int, rate, kind: str, report: dict):
    st = int(float(_text(ti, "start", "0") or 0))
    en = int(float(_text(ti, "end", str(st)) or st))
    dur = en - st
    if dur <= 0:
        _report_append(report, "transition", _text(_first(ti, "effect"), "name", "") or "Transition",
                       "转场时长无效（已丢弃）")
        return None

    align = (_text(ti, "alignment", "center") or "center").lower()
    cut_pt = _num(_text(ti, "cutPoint", ""))
    if cut_pt is not None:
        cut = int(round(cut_pt))
    elif align == "start":
        cut = st
    elif align == "end":
        cut = en
    else:
        cut = st + dur // 2

    if st <= cut_frame <= en:
        in_off = cut_frame - st
        out_off = en - cut_frame
    else:
        in_off = max(0, min(dur, cut - st))
        out_off = dur - in_off

    effect = _first(ti, "effect")
    name = (_text(effect, "name", "") or _text(effect, "effectid", "")
            or _text(ti, "name", "") or "Transition")
    eid = _text(effect, "effectid", "")
    blob = f"{name} {eid}".lower()
    ttype = (otio.schema.TransitionTypes.SMPTE_Dissolve
             if any(w in blob for w in _DISSOLVE_HINTS)
             else otio.schema.TransitionTypes.Custom)
    tr = otio.schema.Transition(
        name=name,
        transition_type=ttype,
        in_offset=otio.opentime.RationalTime(float(in_off), float(rate)),
        out_offset=otio.opentime.RationalTime(float(out_off), float(rate)),
    )
    # 原始 transitionitem 整段保留（effect 参数等），写回 xmeml 时原样输出
    tr.metadata["xmeml"] = {
        "effect_name": _text(effect, "name", "") or name, "effectid": eid, "alignment": align,
        "start": st, "end": en, "raw": el_to_obj(ti),
    }
    report["mapped"]["transitions"] += 1
    return tr


def read(path, opts: Options | None = None):
    opts = opts or Options()
    root = ET.parse(path).getroot()
    if _local(root.tag) not in ("xmeml", "sequence"):
        raise ValueError("不是 xmeml（FCP7 / Premiere / DaVinci）XML")
    seq = root if _local(root.tag) == "sequence" else None
    if seq is None:
        if _local(root.tag) == "xmeml":
            seqs = [c for c in list(root) if _local(c.tag) == "sequence"]
        else:
            seqs = []
        if not seqs:
            seqs = [e for e in root.iter() if _local(e.tag) == "sequence"]
        if not seqs:
            raise ValueError("xmeml 中没有 sequence")
        idx = int(getattr(opts, "timeline_index", 0) or 0)
        if idx < 0 or idx >= len(seqs):
            raise ValueError(f"xmeml 中共有 {len(seqs)} 条 sequence，序号 {idx} 超出范围")
        seq = seqs[idx]

    app = _resolve_app(path, opts)
    report = {
        "app": app,
        "mapped": {"speed": 0, "freeze": 0, "transitions": 0, "ppro_ticks": 0, "links": 0},
        "dropped": [],
        "dropped_count": 0,
    }

    rate = _rate_from_node(_first(seq, "rate"), opts.fps or 25.0)
    if opts.fps:
        rate = fps_fraction(opts.fps)

    media = _first(seq, "media")
    video_node = _first(media, "video") if media is not None else None
    audio_node = _first(media, "audio") if media is not None else None

    fmt = _first(video_node, "format") if video_node is not None else None
    sc = _first(fmt, "samplecharacteristics") if fmt is not None else None
    width = int(_text(sc, "width", "1920") or 1920) if sc is not None else 1920
    height = int(_text(sc, "height", "1080") or 1080) if sc is not None else 1080
    if sc is not None and _first(sc, "rate") is not None:
        rate = _rate_from_node(_first(sc, "rate"), float(rate))

    timeline = otio.schema.Timeline(name=_text(seq, "name", "") or "xmeml Timeline")
    set_timeline_rate(timeline, rate)
    timeline.metadata["xmeml"] = {
        "version": root.get("version", "4") if _local(root.tag) == "xmeml" else "4",
        "format": {"width": width, "height": height},
        "app": app,
    }
    comment = _text(seq, "comment", "")
    if comment:
        timeline.metadata["xmeml"]["comment"] = comment

    # 序列时间码 → OTIO global_start_time（无损；剪映等不支持的格式写出时丢弃并记警告）
    tc_el = _first(seq, "timecode")
    if tc_el is not None:
        tc_str = _text(tc_el, "string", "")
        tc_fmt = _text(tc_el, "displayformat", "")
        tc_rate = _rate_from_node(_first(tc_el, "rate"), float(rate))
        tc_frame = _num(_text(tc_el, "frame", ""))
        if tc_frame is None and tc_str:
            try:
                tc_frame = float(parse_timecode(tc_str, tc_rate))
            except ValueError:
                tc_frame = None
        timeline.metadata["xmeml"]["timecode"] = {
            "string": tc_str, "frame": tc_frame, "displayformat": tc_fmt,
        }
        if tc_frame:
            timeline.global_start_time = otio.opentime.RationalTime(float(tc_frame), float(rate))
            report["mapped"]["timecode"] = 1
    seq_in = _text(seq, "in", "")
    seq_out = _text(seq, "out", "")
    if seq_in or seq_out:
        timeline.metadata["xmeml"]["in_out"] = {"in": seq_in, "out": seq_out}

    # 文件表：id -> 素材信息（路径、名称、完整时长、帧率、时间码）
    file_map: dict = {}
    for f in _find_all(seq, "file"):
        fid = f.get("id")
        if not fid:
            continue
        if _text(f, "pathurl", "") or _text(f, "name", ""):
            file_map[fid] = _file_info(f)

    seq_duration = int(float(_text(seq, "duration", "0") or 0))

    def parse_track(track_el, kind, index=1):
        track = new_track(f"{kind[0].upper()}{index}", kind)
        t_enabled = _text(track_el, "enabled", "TRUE").strip().upper() not in ("FALSE", "0", "NO")
        t_locked = _text(track_el, "locked", "FALSE").strip().upper() in ("TRUE", "1", "YES")
        track.enabled = t_enabled
        track.metadata["xmeml"] = {"enabled": t_enabled, "locked": t_locked}
        entries = []
        for ch in list(track_el):
            tag = _local(ch.tag)
            if tag not in ("clipitem", "transitionitem"):
                continue
            st = int(float(_text(ch, "start", "-1") or -1))
            en = int(float(_text(ch, "end", "-1") or -1))
            entries.append({"kind": "clip" if tag == "clipitem" else "transition",
                            "el": ch, "st": st, "en": en, "st_eff": st, "en_eff": en})

        def cut_point(e):
            align = (_text(e["el"], "alignment", "") or "").lower()
            if align == "start":
                return e["st"]
            if align == "end":
                return e["en"]
            return int(round((e["st"] + e["en"]) / 2.0))

        # Resolve 导出的 xmeml 对「头/尾带转场（或变速）」的片段会写 start=-1 / end=-1，
        # 真正边界由相邻 transitionitem 的切点决定。按文档顺序迭代回推有效区间：
        # 起点向前找锚点（转场切点 / 上一个片段的结束），终点向后找锚点（转场切点 / 下一个片段的起点 / 序列时长）。
        for _ in range(len(entries) + 1):
            changed = False
            for i, e in enumerate(entries):
                if e["kind"] != "clip":
                    continue
                if e["st_eff"] < 0:
                    anchor = None
                    for j in range(i - 1, -1, -1):
                        p = entries[j]
                        if p["kind"] == "transition":
                            anchor = cut_point(p)
                            break
                        if p["kind"] == "clip" and p["en_eff"] >= 0:
                            anchor = p["en_eff"]
                            break
                    if anchor is not None:
                        e["st_eff"] = anchor
                        changed = True
                if e["en_eff"] < 0:
                    anchor = None
                    for j in range(i + 1, len(entries)):
                        n = entries[j]
                        if n["kind"] == "transition":
                            anchor = cut_point(n)
                            break
                        if n["kind"] == "clip" and n["st_eff"] >= 0:
                            anchor = n["st_eff"]
                            break
                    if anchor is None and seq_duration > e["st_eff"]:
                        anchor = seq_duration
                    if anchor is not None:
                        e["en_eff"] = anchor
                        changed = True
            if not changed:
                break

        cur = 0
        prev = None
        last_was_transition = False
        pending_shift = 0
        for i, e in enumerate(entries):
            el = e["el"]
            if e["kind"] == "clip":
                st = max(0, e["st_eff"])
                dur = e["en_eff"] - st
                if dur <= 0:
                    _report_append(report, "clip", _text(el, "name", "") or "",
                                   "片段时长无效（start/end 为 -1 且无法从转场/相邻片段回推，已跳过）")
                    continue
                if st > cur:
                    gap = new_gap(st - cur, rate)
                    track.append(gap)
                    prev = gap
                clip, _dur = _read_clip(el, kind, rate, report, app, file_map,
                                        dur_override=dur, handle_shift=pending_shift)
                pending_shift = 0
                track.append(clip)
                prev = clip
                last_was_transition = False
                cur = max(cur, st + dur)
            else:
                nxt = next((x for x in entries[i + 1:] if x["kind"] == "clip"), None)
                effect = _first(el, "effect")
                tname = _text(effect, "name", "") or _text(el, "name", "") or "Transition"
                if nxt is None:
                    _report_append(report, "transition", tname,
                                   "片尾转场缺少后继片段（已丢弃）")
                    continue
                if last_was_transition:
                    _report_append(report, "transition", tname, "连续转场（已丢弃）")
                    continue
                cut_expected = cut_point(e)
                if abs(cut_expected - max(0, nxt["st_eff"])) > 1:
                    _report_append(report, "transition", tname,
                                   "转场没有落在相邻片段的切点上（已丢弃）")
                    continue
                if max(0, nxt["st_eff"]) > cur:
                    # 转场前面是留白（Resolve 会把「留白 + 转场 + 片段」写成这样）
                    gap = new_gap(max(0, nxt["st_eff"]) - cur, rate)
                    track.append(gap)
                    prev = gap
                    cur = max(0, nxt["st_eff"])
                tr = _make_transition(el, cur, rate, kind, report)
                if tr is None:
                    continue
                if prev is None and float(tr.in_offset.value) > 0:
                    _report_append(report, "transition", tname,
                                   "片头转场缺少前一个片段且入偏移大于 0（已丢弃）")
                    continue
                track.append(tr)
                # Resolve：转场后片段的 <in> 写在转场起点，读入时按切点补上入偏移
                pending_shift = int(round(tr.in_offset.value)) if app == "resolve" else 0
                prev = None
                last_was_transition = True
        # 轨道补齐到序列时长（xmeml 的 sequence/duration 就是整条时间线的长度）
        if seq_duration > cur:
            track.append(new_gap(seq_duration - cur, rate))
        return track

    for i, t in enumerate(_children(video_node, "track"), 1):
        timeline.tracks.append(parse_track(t, "video", i))
    for i, t in enumerate(_children(audio_node, "track"), 1):
        timeline.tracks.append(parse_track(t, "audio", i))

    for mk in _children(seq, "marker"):
        name = _text(mk, "name", "")
        in_f = int(float(_text(mk, "in", "0") or 0))
        out_f = int(float(_text(mk, "out", str(in_f + 1)) or in_f + 1))
        add_marker(timeline.tracks, name, in_f, max(1, out_f - in_f), rate, _text(mk, "comment", "") or None)

    timeline.metadata["otio_bridge"]["xmeml_import"] = report
    return timeline


def _file_url(ci, file_map: dict):
    """查 clipitem 的 file 引用（读取时建立的文件表）。"""
    fnode = _first(ci, "file")
    if fnode is None:
        return None, ""
    fid = fnode.get("id")
    info = file_map.get(fid) if fid else None
    if info is None:
        info = {"pathurl": _text(fnode, "pathurl", ""), "name": _text(fnode, "name", "")}
    url = info.get("pathurl") or info.get("name") or None
    return url, info.get("name", "")


# ---------------------------------------------------------------------------
# 写出
# ---------------------------------------------------------------------------

def _write_rate(parent, rate):
    f = fps_fraction(rate)
    nf = nominal_fps(f)
    ntsc = f.denominator != 1
    r = ET.SubElement(parent, "rate")
    ET.SubElement(r, "timebase").text = str(nf)
    ET.SubElement(r, "ntsc").text = "TRUE" if ntsc else "FALSE"


def _flavor(timeline, opts: Options | None) -> str:
    """输出风格：手动指定 > 时间线记录来源 > xmeml.app > fcp7。"""
    sel = str(getattr(opts, "xml_source", "auto") or "auto").lower() if opts is not None else "auto"
    if sel in ("premiere", "resolve", "fcp7"):
        return sel
    sa = timeline.metadata.get("source_app") or {}
    app = sa.get("app") if hasattr(sa, "get") else None
    if app in ("premiere", "resolve", "fcp7"):
        return app
    xmd = timeline.metadata.get("xmeml") or {}
    app = xmd.get("app") if hasattr(xmd, "get") else None
    if app in ("premiere", "resolve", "fcp7"):
        return app
    return "fcp7"


def _write_speed_filter(ci, scalar: float, reverse: bool, kind: str, flavor: str):
    """按目标软件风格写回变速滤镜。"""
    percent = abs(float(scalar)) * 100.0
    if percent >= 10 or percent == 0:
        pct_txt = f"{percent:.4f}".rstrip("0").rstrip(".")
    else:
        pct_txt = f"{percent:.4f}".rstrip("0").rstrip(".")

    if flavor == "premiere":
        name, eid, pname = "Time Remap", "Time Remap", "Speed"
    else:
        name, eid, pname = "Timeremap", "timeremap", "speed"

    flt = ET.SubElement(ci, "filter")
    eff = ET.SubElement(flt, "effect")
    ET.SubElement(eff, "name").text = name
    ET.SubElement(eff, "effectid").text = eid
    ET.SubElement(eff, "effectcategory").text = "motion"
    ET.SubElement(eff, "effecttype").text = "motion"
    ET.SubElement(eff, "mediatype").text = kind
    p = ET.SubElement(eff, "parameter")
    ET.SubElement(p, "parameterid").text = "speed"
    ET.SubElement(p, "name").text = pname
    ET.SubElement(p, "valuemax").text = "1000"
    ET.SubElement(p, "valuemin").text = "-10000"
    ET.SubElement(p, "value").text = pct_txt
    p2 = ET.SubElement(eff, "parameter")
    ET.SubElement(p2, "parameterid").text = "reverse"
    ET.SubElement(p2, "name").text = "reverse"
    ET.SubElement(p2, "value").text = "TRUE" if reverse else "FALSE"


def _write_curve_filter(ci, curve: dict, kind: str, flavor: str, rate):
    """把变速曲线写成 Time Remap / Timeremap 滤镜（graphdict 关键帧：when=曲线时间，value=源时间）。"""
    if flavor == "premiere":
        name, eid = "Time Remap", "Time Remap"
    else:
        name, eid = "Timeremap", "timeremap"
    flt = ET.SubElement(ci, "filter")
    eff = ET.SubElement(flt, "effect")
    ET.SubElement(eff, "name").text = name
    ET.SubElement(eff, "effectid").text = eid
    ET.SubElement(eff, "effectcategory").text = "motion"
    ET.SubElement(eff, "effecttype").text = "motion"
    ET.SubElement(eff, "mediatype").text = kind
    ratio = curve.get("speed_ratio")
    if ratio is not None:
        p = ET.SubElement(eff, "parameter")
        ET.SubElement(p, "parameterid").text = "speed"
        ET.SubElement(p, "name").text = "speed"
        ET.SubElement(p, "value").text = f"{float(ratio) * 100.0:.4f}".rstrip("0").rstrip(".")
    p2 = ET.SubElement(eff, "parameter")
    ET.SubElement(p2, "parameterid").text = "reverse"
    ET.SubElement(p2, "name").text = "reverse"
    ET.SubElement(p2, "value").text = "FALSE"
    p3 = ET.SubElement(eff, "parameter")
    ET.SubElement(p3, "parameterid").text = "graphdict"
    ET.SubElement(p3, "name").text = "graphdict"
    for t, v in curve.get("keyframes") or []:
        kf = ET.SubElement(p3, "keyframe")
        ET.SubElement(kf, "when").text = _num_text(float(t) * float(rate))
        ET.SubElement(kf, "value").text = _num_text(float(v) * float(rate))
    return flt


def _num_text(v) -> str:
    """帧数文本：整数直接写整数，小数保留最多 6 位。"""
    try:
        fv = float(v)
    except (TypeError, ValueError):
        return str(v)
    if abs(fv - round(fv)) < 1e-9:
        return str(int(round(fv)))
    return f"{fv:.6f}".rstrip("0").rstrip(".")


def _write_transition(track_el, tr, cut_frame: int, kind: str, rate):
    meta = {}
    try:
        meta = tr.metadata.get("xmeml") or {}
    except Exception:
        meta = {}
    in_off = int(round(tr.in_offset.value)) if tr.in_offset is not None else 0
    out_off = int(round(tr.out_offset.value)) if tr.out_offset is not None else 0
    st = max(0, cut_frame - in_off)
    en = cut_frame + out_off
    if en <= st:
        en = st + 1

    is_dissolve = str(getattr(tr, "transition_type", "")).endswith("SMPTE_Dissolve")
    name = (meta.get("effect_name") if hasattr(meta, "get") else None) or tr.name \
        or ("Cross Dissolve" if is_dissolve else "Transition")
    eid = (meta.get("effectid") if hasattr(meta, "get") else None) \
        or ("Cross Dissolve" if is_dissolve else name)

    if in_off == 0:
        align = "start"
    elif out_off == 0:
        align = "end"
    else:
        align = "center"

    ti = ET.SubElement(track_el, "transitionitem")
    ET.SubElement(ti, "start").text = str(st)
    ET.SubElement(ti, "end").text = str(en)
    ET.SubElement(ti, "alignment").text = align
    _write_rate(ti, rate)

    raw = meta.get("raw") if hasattr(meta, "get") else None
    if raw is not None:
        # 原始 transitionitem 的其余内容（effect 及其参数、name 等）原样输出，位置字段用当前布局
        for child in list(raw.get("children") or []):
            tag = str(child.get("tag")) if hasattr(child, "get") else ""
            if tag in ("start", "end", "alignment", "rate", "cutPoint"):
                continue
            obj_to_el(ti, child)
        return ti

    eff = ET.SubElement(ti, "effect")
    ET.SubElement(eff, "name").text = name
    ET.SubElement(eff, "effectid").text = eid
    ET.SubElement(eff, "effectcategory").text = "Dissolve" if is_dissolve else "transition"
    ET.SubElement(eff, "effecttype").text = "transition"
    ET.SubElement(eff, "mediatype").text = kind
    return ti


def write(timeline, path, opts: Options | None = None):
    opts = opts or Options()
    rate = timeline_rate(timeline)
    f = fps_fraction(rate)
    nf = nominal_fps(f)
    flavor = _flavor(timeline, opts)
    report = export_report(timeline, "xmeml")
    # 用户显式指定了来源软件：变速滤镜按指定风格重写（不走原样输出）
    forced_flavor = str(getattr(opts, "xml_source", "auto") or "auto").lower() in ("premiere", "resolve", "fcp7")

    md = timeline.metadata.get("xmeml") or {}
    fmt_md = md.get("format") or {}
    width = int(fmt_md.get("width") or 1920)
    height = int(fmt_md.get("height") or 1080)

    video_tracks = [t for t in timeline.tracks if t.kind != otio.schema.TrackKind.Audio]
    audio_tracks = [t for t in timeline.tracks if t.kind == otio.schema.TrackKind.Audio]

    def walk_track(track):
        """按 OTIO 语义遍历：转场不占时长（在相邻片段切点处叠放）。"""
        cur = 0
        for item in track:
            if isinstance(item, otio.schema.Transition):
                yield cur, item, None
                continue
            dur = item_duration_at(item, rate) if item.source_range else 0
            yield cur, item, dur
            cur += dur

    total = 0
    for t in video_tracks + audio_tracks:
        for start, item, dur in walk_track(t):
            if dur is not None:
                total = max(total, start + dur)

    # 先给每个 clip 分配 id（来源是 xmeml 且 id 未冲突时沿用原 id），并建立 旧 id -> 新 id 的映射（用于 <link>）
    id_map: dict[str, str] = {}
    new_ids: dict[int, str] = {}
    counter = {"n": 1}
    reserved: set[str] = set()
    for t in video_tracks + audio_tracks:
        for _, item, dur in walk_track(t):
            if isinstance(item, otio.schema.Clip):
                try:
                    old = (item.metadata.get("xmeml") or {}).get("clipitem_id")
                except Exception:
                    old = None
                if old:
                    reserved.add(str(old))
    used_ids: set[str] = set()
    for t in video_tracks + audio_tracks:
        for _, item, dur in walk_track(t):
            if isinstance(item, otio.schema.Clip):
                try:
                    old = (item.metadata.get("xmeml") or {}).get("clipitem_id")
                except Exception:
                    old = None
                cid = None
                if old and str(old) not in used_ids:
                    cid = str(old)
                else:
                    while f"clipitem-{counter['n']}" in reserved or f"clipitem-{counter['n']}" in used_ids:
                        counter["n"] += 1
                    cid = f"clipitem-{counter['n']}"
                    counter["n"] += 1
                used_ids.add(cid)
                new_ids[id(item)] = cid
                if old:
                    id_map[str(old)] = cid

    version = "5" if flavor == "resolve" else "4"
    root = ET.Element("xmeml", {"version": version})
    seq = ET.SubElement(root, "sequence", {"id": "sequence-1"})
    ET.SubElement(seq, "name").text = timeline.name or "Timeline"
    comment = md.get("comment") if hasattr(md, "get") else None
    if comment:
        ET.SubElement(seq, "comment").text = str(comment)
    ET.SubElement(seq, "duration").text = str(total)
    _write_rate(seq, rate)

    # 序列时间码：有 global_start_time 就按它写（无损往返）
    tc_start = 0
    gst = timeline.global_start_time
    if gst is not None:
        try:
            tc_start = int(round(float(gst.value) * float(rate) / float(gst.rate or rate)))
        except Exception:  # noqa: BLE001
            tc_start = 0
    tcmd = md.get("timecode") if hasattr(md, "get") else None
    display = str(tcmd.get("displayformat") or "") if hasattr(tcmd, "get") else ""
    drop = (display.upper() == "DF") if display else is_drop_frame_rate(rate)
    tc = ET.SubElement(seq, "timecode")
    _write_rate(tc, rate)
    ET.SubElement(tc, "string").text = format_timecode(tc_start, rate, drop_frame=drop)
    ET.SubElement(tc, "frame").text = str(tc_start)
    if display:
        ET.SubElement(tc, "displayformat").text = display

    media = ET.SubElement(seq, "media")
    video = ET.SubElement(media, "video")
    vfmt = ET.SubElement(video, "format")
    vsc = ET.SubElement(vfmt, "samplecharacteristics")
    _write_rate(vsc, rate)
    ET.SubElement(vsc, "width").text = str(width)
    ET.SubElement(vsc, "height").text = str(height)
    ET.SubElement(vsc, "pixelaspectratio").text = "square"
    ET.SubElement(vsc, "fielddominance").text = "none"

    audio = ET.SubElement(media, "audio")

    file_ids: dict[str, str] = {}
    file_info: dict[str, dict] = {}
    file_counter = {"n": 1}

    def ensure_file(url, name):
        if not url:
            return None
        if url in file_ids:
            return file_ids[url]
        fid = f"file-{file_counter['n']}"
        file_counter["n"] += 1
        file_ids[url] = fid
        file_info[url] = {"id": fid, "url": url, "name": name or basename(url) or "clip"}
        return fid

    def add_file_el(clipitem, clip, kind, fallback_duration):
        url = clip_url(clip)
        fid = ensure_file(url, clip.name)
        if fid is None:
            return
        info = file_info[url]
        ref = clip.media_reference
        ar = getattr(ref, "available_range", None) if ref is not None else None
        frate = float(rate)
        fstart = 0
        fduration = int(fallback_duration)
        if ar is not None and ar.duration.rate:
            frate = float(ar.duration.rate)
            fstart = int(round(ar.start_time.value))
            fduration = int(round(ar.duration.value))
        fe = ET.SubElement(clipitem, "file", {"id": fid})
        ET.SubElement(fe, "name").text = str(getattr(ref, "name", "") or info["name"])
        ET.SubElement(fe, "pathurl").text = info["url"]
        _write_rate(fe, frate)
        ET.SubElement(fe, "duration").text = str(fduration)
        if fstart:
            ftc = ET.SubElement(fe, "timecode")
            _write_rate(ftc, frate)
            ET.SubElement(ftc, "string").text = format_timecode(
                fstart, frate, drop_frame=is_drop_frame_rate(frate))
            ET.SubElement(ftc, "frame").text = str(fstart)
        fmedia = ET.SubElement(fe, "media")
        if kind == "video":
            fv = ET.SubElement(fmedia, "video")
            fsc = ET.SubElement(fv, "samplecharacteristics")
            ET.SubElement(fsc, "width").text = str(width)
            ET.SubElement(fsc, "height").text = str(height)
        else:
            fa = ET.SubElement(fmedia, "audio")
            ET.SubElement(fa, "channelcount").text = "2"

    def write_track(track, kind, track_index):
        tr = ET.SubElement(video if kind == "video" else audio, "track")
        tmd = track.metadata.get("xmeml") or {}
        t_enabled = bool(track.enabled) and bool(tmd.get("enabled", True) if hasattr(tmd, "get") else True)
        ET.SubElement(tr, "enabled").text = "TRUE" if t_enabled else "FALSE"
        ET.SubElement(tr, "locked").text = "TRUE" if (tmd.get("locked", False) if hasattr(tmd, "get") else False) else "FALSE"
        prev_in_offset = 0
        for start, item, dur in walk_track(track):
            if isinstance(item, otio.schema.Transition):
                _write_transition(tr, item, start, kind, rate)
                prev_in_offset = int(round(item.in_offset.value)) if item.in_offset is not None else 0
                continue
            if isinstance(item, otio.schema.Gap):
                continue
            if not isinstance(item, otio.schema.Clip):
                continue
            cid = new_ids.get(id(item)) or f"clipitem-{counter['n']}"
            if cid == f"clipitem-{counter['n']}":
                counter["n"] += 1
            ci = ET.SubElement(tr, "clipitem", {"id": cid})
            ET.SubElement(ci, "name").text = item.name or ""
            ET.SubElement(ci, "enabled").text = "TRUE" if item.enabled else "FALSE"
            ET.SubElement(ci, "duration").text = str(dur)
            _write_rate(ci, rate)

            info = clip_speed(item)
            src_in = item_start_at(item, rate) if item.source_range else 0
            # Resolve 约定：转场后片段的 <in> 写在转场起点（比切点早入偏移那么多帧）
            shift = prev_in_offset if flavor == "resolve" else 0
            prev_in_offset = 0
            in_written = float(src_in)
            if info is None or info["kind"] == "freeze":
                src_out = float(src_in + dur)
            elif info["kind"] == "constant":
                src_out = float(src_in) + round(dur * abs(info["scalar"]))
            else:
                curve = info.get("curve") or {}
                ls = curve.get("local_start")
                if ls is None:
                    try:
                        ls = curve_time_at_value(curve.get("keyframes") or [], float(src_in) / float(rate))
                    except Exception:  # noqa: BLE001
                        ls = None
                in_written = float(ls) * float(rate) if ls is not None else float(src_in)
                src_out = in_written + dur

            ET.SubElement(ci, "start").text = str(start)
            ET.SubElement(ci, "end").text = str(start + dur)
            ET.SubElement(ci, "in").text = _num_text(in_written - shift)
            ET.SubElement(ci, "out").text = _num_text(src_out - shift)
            if flavor == "premiere":
                ET.SubElement(ci, "pproTicksIn").text = str(int(round((in_written - shift) / float(rate) * TICKS_PER_SECOND)))
                ET.SubElement(ci, "pproTicksOut").text = str(int(round((src_out - shift) / float(rate) * TICKS_PER_SECOND)))

            add_file_el(ci, item, kind, src_in + dur)

            try:
                xmd = item.metadata.get("xmeml") or {}
            except Exception:
                xmd = {}
            if xmd.get("comments"):
                ET.SubElement(ci, "comments").text = str(xmd.get("comments"))
            if xmd.get("compositemode"):
                ET.SubElement(ci, "compositemode").text = str(xmd.get("compositemode"))

            # 效果：有原始 filter 的原样输出；变速没有原始数据的按风格合成；其余记入丢弃报告。
            # 用户显式指定了 XML 来源软件（--xml-source）时，变速滤镜按指定风格重写，不走原样输出。
            verbatim_speed = False
            for eff in getattr(item, "effects", None) or []:
                emd = {}
                try:
                    emd = eff.metadata.get("xmeml") or {}
                except Exception:
                    emd = {}
                raw = emd.get("filter") if hasattr(emd, "get") else None
                is_speed_eff = isinstance(eff, (otio.schema.LinearTimeWarp, otio.schema.FreezeFrame,
                                               otio.schema.TimeEffect))
                if raw is not None and not (forced_flavor and is_speed_eff):
                    obj_to_el(ci, raw)
                    if is_speed_eff:
                        verbatim_speed = True
                    continue
                if isinstance(eff, (otio.schema.LinearTimeWarp, otio.schema.FreezeFrame)):
                    continue
                if isinstance(eff, otio.schema.TimeEffect) and info is not None and info.get("effect") is eff:
                    continue
                report_drop(report, "effect",
                            str(getattr(eff, "effect_name", "") or getattr(eff, "name", "") or ""),
                            "该效果没有 xmeml 原始数据，无法写出（已丢弃）")

            if info is not None and not verbatim_speed:
                if info["kind"] == "curve":
                    _write_curve_filter(ci, info.get("curve") or {}, kind, flavor, rate)
                else:
                    _write_speed_filter(ci, info["scalar"], info["reverse"], kind, flavor)

            # Premiere 链接组：把旧 clipitem id 映射到新 id
            links = xmd.get("links") or []
            for lk in links:
                if not hasattr(lk, "get"):
                    continue
                ref_old = lk.get("linkclipref")
                ref_new = id_map.get(str(ref_old)) if ref_old else None
                if not ref_new:
                    continue
                le = ET.SubElement(ci, "link")
                ET.SubElement(le, "linkclipref").text = ref_new
                for k in ("mediatype", "trackindex", "clipindex", "groupindex"):
                    if lk.get(k) is not None:
                        ET.SubElement(le, k).text = str(lk.get(k))

            if kind == "audio":
                st = ET.SubElement(ci, "sourcetrack")
                stmd = xmd.get("sourcetrack") or {}
                ET.SubElement(st, "mediatype").text = str(stmd.get("mediatype") or "audio")
                ET.SubElement(st, "track").text = str(stmd.get("track") or "1")
        return tr

    for i, t in enumerate(video_tracks):
        write_track(t, "video", i)
    for i, t in enumerate(audio_tracks):
        write_track(t, "audio", i)

    for mk in timeline.tracks.markers:
        st = int(round(mk.marked_range.start_time.value))
        du = int(round(mk.marked_range.duration.value or 1))
        m = ET.SubElement(seq, "marker")
        ET.SubElement(m, "name").text = mk.name or ""
        ET.SubElement(m, "in").text = str(st)
        ET.SubElement(m, "out").text = str(st + max(1, du))
        if mk.metadata.get("otio_bridge", {}).get("comment"):
            ET.SubElement(m, "comment").text = mk.metadata["otio_bridge"]["comment"]

    # 时间线 / 轨道上的标记以外的轨道级效果（OTIO 允许）无法写进 xmeml
    for holder, label in [(timeline.tracks, "Stack"), *[(t, t.name or "Track") for t in timeline.tracks]]:
        for eff in getattr(holder, "effects", None) or []:
            report_drop(report, "effect", str(getattr(eff, "effect_name", "") or getattr(eff, "name", "") or label),
                        "轨道 / 容器级效果 xmeml 无法表达（已丢弃）")
    for t in timeline.tracks:
        for mk in getattr(t, "markers", None) or []:
            report_drop(report, "marker", mk.name or "", "轨道级标记 xmeml 无法表达（已丢弃）")

    ET.indent(root, space="  ")
    text = '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n' + ET.tostring(root, encoding="unicode") + "\n"
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
