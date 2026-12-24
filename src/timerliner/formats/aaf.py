"""AAV（Advanced Authoring Format）基础读写，基于 pyaaf2。

只处理基础 Composition：视频/音频轨道、SourceClip/Filler、MasterMob/SourceMob 引用与
NetworkLocator 媒体路径。不处理特效、转场、关键帧、描述符细节。
"""
from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import opentimelineio as otio

from ..pathspec import basename, to_file_url
from ..otio_utils import (
    item_duration_at,
    clip_url,
    new_clip,
    new_gap,
    new_track,
    set_timeline_rate,
    timeline_rate,
)
from ..timecode import fps_float, fps_fraction, nominal_fps
from .base import Options

try:
    import aaf2  # pyaaf2
except Exception:  # pragma: no cover
    aaf2 = None


def _require_aaf():
    if aaf2 is None:
        raise RuntimeError("读取/写入 AAF 需要安装 pyaaf2：pip install pyaaf2")


def _locator_urls(descriptor):
    urls = []
    if descriptor is None:
        return urls
    try:
        locs = descriptor["Locator"]
        for loc in locs:
            try:
                u = loc["URLString"].value
                if u:
                    urls.append(str(u))
            except Exception:
                pass
    except Exception:
        pass
    return urls


def _mob_descriptor(mob):
    for attr in ("descriptor",):
        try:
            d = getattr(mob, attr)
            if d is not None:
                return d
        except Exception:
            pass
    try:
        return mob["Descriptor"].value
    except Exception:
        return None


def _resolve_url(mob, mob_by_id, depth=0):
    if mob is None or depth > 6:
        return None
    if isinstance(mob, aaf2.mobs.SourceMob):
        urls = _locator_urls(_mob_descriptor(mob))
        if urls:
            return urls[0]
        return None
    # MasterMob: 沿 slot -> segment -> SourceClip 找 SourceMob
    for slot in mob.slots:
        try:
            seg = slot.segment
        except Exception:
            continue
        comps = getattr(seg, "components", None)
        if comps is None:
            continue
        for comp in comps:
            if isinstance(comp, aaf2.components.SourceClip):
                src = mob_by_id.get(str(comp.mob_id))
                url = _resolve_url(src, mob_by_id, depth + 1)
                if url:
                    return url
    return None


def read(path, opts: Options | None = None):
    _require_aaf()
    opts = opts or Options()
    p = Path(path)
    with aaf2.open(str(p), "r") as f:
        mobs = list(f.content.mobs)
        mob_by_id = {str(m.mob_id): m for m in mobs}
        comps = [m for m in mobs if isinstance(m, aaf2.mobs.CompositionMob)]
        if not comps:
            # 有些文件 toplevel 里只有 MasterMob 形式的 composition
            comps = [m for m in mobs if getattr(m, "usage", None) == "Composition"]
        if not comps:
            raise ValueError("AAF 中没有 CompositionMob")
        idx = opts.timeline_index or 0
        comp = comps[idx] if 0 <= idx < len(comps) else comps[0]

        # 推断帧率
        rate = fps_fraction(opts.fps) if opts.fps else None
        if rate is None:
            for slot in comp.slots:
                try:
                    er = slot.edit_rate
                    if er:
                        rate = fps_fraction(float(er))
                        break
                except Exception:
                    continue
        if rate is None:
            rate = Fraction(25)

        timeline = otio.schema.Timeline(name=comp.name or "AAF Timeline")
        set_timeline_rate(timeline, rate)
        timeline.metadata["aaf"] = {"mob_id": str(comp.mob_id), "duration": len(comps)}

        for slot in comp.slots:
            mk = str(getattr(slot, "media_kind", "") or "").lower()
            if mk not in ("picture", "sound"):
                continue
            kind = "audio" if mk == "sound" else "video"
            track = new_track(slot.name or ("Audio" if kind == "audio" else "Video"), kind)
            cur = 0
            try:
                seg = slot.segment
            except Exception:
                seg = None
            seq_comps = getattr(seg, "components", None) if seg is not None else None
            entries = []
            if seq_comps is not None:
                for c in seq_comps:
                    if isinstance(c, aaf2.components.Filler):
                        length = int(c.length or 0)
                        if length > 0:
                            entries.append((cur, new_gap(length, rate)))
                        cur += length
                    elif isinstance(c, aaf2.components.SourceClip):
                        length = int(c.length or 0)
                        start = int(c.start or 0)
                        src = mob_by_id.get(str(c.mob_id))
                        name = getattr(src, "name", "") if src is not None else ""
                        url = _resolve_url(src, mob_by_id) if src is not None else None
                        clip = new_clip(name, rate=rate, start=start, duration=length, url=url,
                                        media_kind=kind,
                                        metadata={"aaf": {"mob_id": str(c.mob_id), "slot_id": int(c.slot_id or 1)}})
                        entries.append((cur, clip))
                        cur += length
                    elif isinstance(c, aaf2.components.Transition):
                        cur += int(getattr(c, "length", 0) or 0)
            for _, item in entries:
                track.append(item)
            timeline.tracks.append(track)
        return timeline


def write(timeline, path, opts: Options | None = None):
    _require_aaf()
    opts = opts or Options()
    rate = timeline_rate(timeline)
    edit_rate = nominal_fps(rate)
    fps = fps_float(rate)

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)

    def walk(track):
        cur = 0
        for item in track:
            if isinstance(item, otio.schema.Transition):
                continue
            dur = item_duration_at(item, rate) if item.source_range else 0
            yield cur, item, dur
            cur += dur

    with aaf2.open(str(out), "w") as f:
        # SourceMob（每个不同媒体 URL 一个）+ MasterMob（每个 clip 一个）
        source_mobs: dict[str, tuple] = {}
        master_by_clip: dict[int, tuple] = {}

        def get_source(url, kind):
            key = f"{kind}:{url}"
            if key in source_mobs:
                return source_mobs[key]
            sm = f.create.SourceMob(basename(url) if url else "offline")
            f.content.mobs.append(sm)
            if kind == "audio":
                desc = f.create.ImportDescriptor()
                sslot = sm.create_sound_slot(edit_rate)
            else:
                desc = f.create.ImportDescriptor()
                sslot = sm.create_picture_slot(edit_rate)
            if url:
                # 统一走 pathspec：本机存在的路径保持旧行为，其它平台的绝对路径按原产平台转
                # file URI（macOS 上不再把 D:\dir\a.mp4 拼到 cwd 生成垃圾 URI）
                uri = to_file_url(url)
                loc = f.create.NetworkLocator()
                loc["URLString"].value = uri
                desc["Locator"].append(loc)
            sm.descriptor = desc
            source_mobs[key] = (sm, sslot)
            return source_mobs[key]

        def get_master(clip, kind):
            key = id(clip)
            if key in master_by_clip:
                return master_by_clip[key]
            url = clip_url(clip)
            sm, sslot = get_source(url, kind)
            mm = f.create.MasterMob(clip.name or "clip")
            f.content.mobs.append(mm)
            mslot = mm.create_sound_slot(edit_rate) if kind == "audio" else mm.create_picture_slot(edit_rate)
            mseq = f.create.Sequence(media_kind="sound" if kind == "audio" else "picture")
            mslot.segment = mseq
            src_start = int(round(clip.source_range.start_time.value)) if clip.source_range else 0
            dur = int(round(clip.source_range.duration.value)) if clip.source_range else 0
            mseq.components.append(f.create.SourceClip(
                start=0, length=max(src_start + dur, dur), mob_id=sm.mob_id, slot_id=sslot.slot_id,
                media_kind="sound" if kind == "audio" else "picture",
            ))
            master_by_clip[key] = (mm, mslot)
            return master_by_clip[key]

        comp = f.create.CompositionMob(timeline.name or "Timeline")
        f.content.mobs.append(comp)
        slot_no = 1
        for track in timeline.tracks:
            kind = "audio" if track.kind == otio.schema.TrackKind.Audio else "video"
            slot = comp.create_timeline_slot(edit_rate, slot_id=slot_no)
            slot_no += 1
            slot.name = track.name or ("V1" if kind == "video" else "A1")
            seq = f.create.Sequence(media_kind="sound" if kind == "audio" else "picture")
            slot.segment = seq
            for start, item, dur in walk(track):
                if isinstance(item, otio.schema.Gap):
                    if dur > 0:
                        seq.components.append(f.create.Filler(length=dur, media_kind="sound" if kind == "audio" else "picture"))
                    continue
                if not isinstance(item, otio.schema.Clip):
                    continue
                mm, mslot = get_master(item, kind)
                src_start = int(round(item.source_range.start_time.value)) if item.source_range else 0
                seq.components.append(f.create.SourceClip(
                    start=src_start, length=dur, mob_id=mm.mob_id, slot_id=mslot.slot_id,
                    media_kind="sound" if kind == "audio" else "picture",
                ))
        f.save()
