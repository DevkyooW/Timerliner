"""CMX3600 EDL 与 OTIO 互转（兼容 .edr 扩展名）。

EDL 不携带帧率，读取时用 --fps 指定（默认 25）。
事件行解析：event / reel / track / transition [duration] / src_in / src_out / rec_in / rec_out。
"""
from __future__ import annotations

import re
from fractions import Fraction
from pathlib import Path

import opentimelineio as otio

from ..otio_utils import (
    item_duration_at,
    new_clip,
    new_gap,
    new_track,
    set_timeline_rate,
    timeline_rate,
)
from ..timecode import (
    format_timecode,
    fps_fraction,
    is_drop_frame_rate,
    parse_timecode,
)
from .base import Options

_TC = r"\d{2}:\d{2}:\d{2}[:;]\d{2}"
_EVENT_RE = re.compile(rf"^(\d+)\s+(\S+)\s+(\S+)\s+(\S+)(?:\s+(\S+))?\s+({_TC})\s+({_TC})\s+({_TC})\s+({_TC})\s*$")
_FROM_RE = re.compile(r"^\*\s*(FROM CLIP NAME|FROM FILE|TO CLIP NAME|SOURCE FILE|COMMENT)\s*:\s*(.*)$", re.I)


def _parse_track_spec(spec: str, clip: dict) -> list[str]:
    s = spec.upper()
    out = []
    if "V" in s:
        out.append("V")
    if "A" in s:
        # AA = A1+A2
        if "AA" in s:
            out.extend(["A1", "A2"])
        else:
            m = re.search(r"A(\d+)", s)
            out.append(f"A{int(m.group(1)) if m else 1}")
    return out


def read(path, opts: Options | None = None):
    opts = opts or Options()
    p = Path(path)
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", errors="replace")

    fps = fps_fraction(opts.fps or 25)
    lines = text.splitlines()
    title = ""
    drop = None
    events = []
    pending = None

    for line in lines:
        s = line.strip()
        if not s:
            continue
        up = s.upper()
        if up.startswith("TITLE:"):
            title = s.split(":", 1)[1].strip()
            continue
        if up.startswith("FCM:"):
            drop = "DROP FRAME" in up and "NON-DROP" not in up
            continue
        m = _EVENT_RE.match(s)
        if m:
            ev = {
                "num": int(m.group(1)), "reel": m.group(2), "track": m.group(3),
                "trans": m.group(4), "transition_duration": m.group(5),
                "src_in": m.group(6), "src_out": m.group(7),
                "rec_in": m.group(8), "rec_out": m.group(9),
                "name": "", "comment": "",
            }
            events.append(ev)
            pending = ev
            continue
        fm = _FROM_RE.match(s)
        if fm and pending is not None:
            key = fm.group(1).upper()
            if key in ("FROM CLIP NAME", "FROM FILE"):
                pending["name"] = fm.group(2).strip()
            elif key in ("COMMENT",):
                pending["comment"] = fm.group(2).strip()
            continue
        # 独立的 FROM CLIP NAME 行
        if s.startswith("*") and pending is not None and "CLIP NAME" in up:
            pending["name"] = s.split(":", 1)[-1].strip()

    if events:
        # 用第一个时间码判断丢帧
        if drop is None:
            drop = ";" in events[0]["src_in"]
        # 解析所有时间码
        def tf(tc):
            m = _EVENT_RE  # noop
            # 丢帧与否由时间码分隔符决定，统一按当前 fps
            return parse_timecode(tc, fps)

        rec_starts = [tf(e["rec_in"]) for e in events]
        base = min(rec_starts) if rec_starts else 0

        v_items: list[list] = [[]]
        a_items: dict[str, list] = {}

        for ev in events:
            src_in = tf(ev["src_in"])
            src_out = tf(ev["src_out"])
            rec_in = tf(ev["rec_in"]) - base
            rec_out = tf(ev["rec_out"]) - base
            dur = max(0, rec_out - rec_in)
            name = ev["name"] or ev["reel"]
            for spec in _parse_track_spec(ev["track"], ev):
                is_video = spec == "V"
                clip = new_clip(
                    name, rate=fps, start=src_in, duration=dur,
                    url=ev["reel"], media_kind="video" if is_video else "audio",
                    metadata={"edl": {"reel": ev["reel"], "event": ev["num"],
                                      "transition": ev["trans"], "comment": ev["comment"]}},
                )
                if is_video:
                    v_items[0].append((rec_in, clip))
                else:
                    a_items.setdefault(spec, []).append((rec_in, clip))

        timeline = otio.schema.Timeline(name=title or "EDL Timeline")
        set_timeline_rate(timeline, fps)

        def build(name_, kind, entries):
            tr = new_track(name_, kind)
            cur = 0
            for start, clip in sorted(entries, key=lambda x: x[0]):
                if start > cur:
                    tr.append(new_gap(start - cur, fps))
                tr.append(clip)
                cur = max(cur, start + int(round(clip.duration().value)))
            return tr

        for entries in v_items:
            if entries:
                timeline.tracks.append(build("V1", "Video", entries))
        for key in sorted(a_items):
            timeline.tracks.append(build(key, "Audio", a_items[key]))
        return timeline

    # 空 EDL
    timeline = otio.schema.Timeline(name=title or "EDL Timeline")
    set_timeline_rate(timeline, fps)
    timeline.tracks.append(new_track("V1", "Video"))
    return timeline


def write(timeline, path, opts: Options | None = None):
    opts = opts or Options()
    rate = fps_fraction(opts.fps) if opts.fps else timeline_rate(timeline)
    fpsf = float(rate)
    nf = round(fpsf)
    drop = opts.drop_frame
    if drop is None:
        drop = is_drop_frame_rate(rate)

    from ..timecode import format_timecode

    # 起始时间码 01:00:00:00 / 01:00:00;00（丢帧时基准帧数按丢帧计数换算）
    base_tc = "01:00:00;00" if drop else "01:00:00:00"
    base_frames = parse_timecode(base_tc, rate)

    def tc(frames: int) -> str:
        return format_timecode(base_frames + int(frames), rate, drop_frame=drop)

    def tc_src(frames: int) -> str:
        return format_timecode(int(frames), rate, drop_frame=drop)

    # 收集事件
    events = []
    for t_idx, track in enumerate(timeline.tracks):
        is_audio = track.kind == otio.schema.TrackKind.Audio
        cur = 0
        for item in track:
            if isinstance(item, otio.schema.Transition):
                continue
            dur = item_duration_at(item, rate) if item.source_range else 0
            if isinstance(item, otio.schema.Clip):
                events.append({
                    "rec": cur, "dur": dur,
                    "src": int(round(item.source_range.start_time.value)) if item.source_range else 0,
                    "kind": "A" if is_audio else "V",
                    "track": t_idx, "clip": item,
                })
            cur += dur

    # 音频轨道序号
    audio_tracks = [i for i, t in enumerate(timeline.tracks) if t.kind == otio.schema.TrackKind.Audio]
    chan = {ti: n + 1 for n, ti in enumerate(audio_tracks)}

    events.sort(key=lambda e: (e["rec"], 0 if e["kind"] == "V" else 1, e["track"]))
    lines = [f"TITLE: {timeline.name or 'Timeline'}",
             f"FCM: {'DROP FRAME' if drop else 'NON-DROP FRAME'}", ""]

    for n, ev in enumerate(events, start=1):
        clip = ev["clip"]
        md = clip.metadata.get("edl") or {}
        reel = (md.get("reel") or clip.name or "AX")[:8].ljust(8)
        if ev["kind"] == "V":
            spec = "V"
        else:
            c = chan.get(ev["track"], 1)
            spec = "A" if c == 1 else f"A{c}"
        src_in = ev["src"]
        src_out = ev["src"] + ev["dur"]
        rec_in = ev["rec"]
        rec_out = ev["rec"] + ev["dur"]
        lines.append(
            f"{n:03d}  {reel} {spec:<5} C        {tc_src(src_in)} {tc_src(src_out)} {tc(rec_in)} {tc(rec_out)}"
        )
        if clip.name:
            lines.append(f"* FROM CLIP NAME: {clip.name}")
        comment = md.get("comment")
        if comment:
            lines.append(f"* COMMENT: {comment}")
        lines.append("")

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    # CMX3600 传统换行是 CRLF：两端统一写 CRLF（Windows 行为不变，macOS 产物更符合规范，
    # 读端用 splitlines() 两边都能读）
    out.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\r\n")
