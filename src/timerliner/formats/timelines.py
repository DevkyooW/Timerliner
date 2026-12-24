"""多时间线输入的统一枚举（FCPXML / xmeml / prproj / drt / drp / aaf / jypack / 剪映草稿 / otio / edl）。

返回统一的条目结构：
    {"index": int, "id": str, "name": str, "fps": float | None,
     "width": int | None, "height": int | None, "duration": float | None,
     "tracks": int | None, "clips": int | None, "encrypted": bool}
写回读取时对应 ``Options.timeline_index``。
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from fractions import Fraction
from pathlib import Path

TICKS_PER_SECOND = 254016000000


def _entry(index, *, id="", name="", fps=None, width=None, height=None,
           duration=None, tracks=None, clips=None, encrypted=False, **extra) -> dict:
    out = {
        "index": int(index), "id": str(id or ""), "name": str(name or f"Timeline {index + 1}"),
        "fps": (round(float(fps), 4) if fps else None),
        "width": (int(width) if width else None),
        "height": (int(height) if height else None),
        "duration": (round(float(duration), 3) if duration is not None else None),
        "tracks": (int(tracks) if tracks is not None else None),
        "clips": (int(clips) if clips is not None else None),
        "encrypted": bool(encrypted),
    }
    out.update(extra)
    return out


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _num(v):
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------- xmeml

def _xmeml_timelines(p: Path) -> list[dict]:
    root = ET.parse(p).getroot()
    if _local(root.tag) == "sequence":
        seqs = [root]
    else:
        seqs = [c for c in list(root) if _local(c.tag) == "sequence"]
        if not seqs:
            seqs = [e for e in root.iter() if _local(e.tag) == "sequence"]
    out = []
    for i, seq in enumerate(seqs):
        name = (seq.findtext("name") or "").strip() or f"Sequence {i + 1}"
        rate_el = seq.find("rate")
        fps = None
        if rate_el is not None:
            tb = _num(rate_el.findtext("timebase"))
            ntsc = (rate_el.findtext("ntsc") or "FALSE").strip().upper() == "TRUE"
            if tb:
                fps = tb * (1000 / 1001) if (ntsc and int(tb) in (24, 30, 60)) else tb
        width = height = None
        sc = seq.find("media/video/format/samplecharacteristics")
        if sc is not None:
            width = _num(sc.findtext("width"))
            height = _num(sc.findtext("height"))
            r = sc.find("rate")
            if r is not None and fps is None:
                tb = _num(r.findtext("timebase"))
                ntsc = (r.findtext("ntsc") or "FALSE").strip().upper() == "TRUE"
                if tb:
                    fps = tb * (1000 / 1001) if (ntsc and int(tb) in (24, 30, 60)) else tb
        dur = _num(seq.findtext("duration"))
        duration = (dur / fps) if (dur and fps) else None
        out.append(_entry(i, id=seq.get("id", "") or f"sequence-{i + 1}", name=name,
                          fps=fps, width=width, height=height, duration=duration,
                          tracks=len(seq.findall("media/video/track")) + len(seq.findall("media/audio/track")),
                          clips=len([c for c in seq.iter() if _local(c.tag) == "clipitem"])))
    return out


# --------------------------------------------------------------------- fcpxml

def _fcpxml_timelines(p: Path) -> list[dict]:
    from .fcpxml import _resolve_path, _attr, _first, _children, _local as floc

    path = _resolve_path(p)
    root = ET.parse(path).getroot()
    resources = _first(root, "resources")
    formats = {}
    if resources is not None:
        for f in _children(resources, "format"):
            fd = _attr(f, "frameDuration")
            rate = None
            if fd:
                try:
                    from ..timecode import parse_seconds
                    rate = float(1 / parse_seconds(fd))
                except Exception:
                    rate = None
            formats[_attr(f, "id")] = {"rate": rate, "width": _attr(f, "width"),
                                       "height": _attr(f, "height")}
    projects = [e for e in root.iter() if floc(e.tag) == "project"]
    entries = []
    for i, proj in enumerate(projects):
        seq = _first(proj, "sequence")
        if seq is None:
            continue
        name = _attr(proj, "name") or _attr(seq, "name") or f"Project {i + 1}"
        fmt = formats.get(_attr(seq, "format"), {})
        from ..timecode import parse_seconds
        dur = None
        try:
            if _attr(seq, "duration"):
                dur = float(parse_seconds(_attr(seq, "duration")))
        except Exception:
            dur = None
        entries.append(_entry(i, id=_attr(seq, "id", "") or _attr(proj, "id", "") or f"project-{i + 1}",
                              name=name, fps=fmt.get("rate"), width=fmt.get("width"),
                              height=fmt.get("height"), duration=dur,
                              tracks=len(_children(_first(seq, "spine"), "asset-clip") or []),
                              clips=sum(1 for e in seq.iter() if floc(e.tag) in
                                        ("asset-clip", "ref-clip", "clip", "video", "audio"))))
    if not entries:
        seq = next((e for e in root.iter() if floc(e.tag) == "sequence"), None)
        if seq is not None:
            fmt = formats.get(_attr(seq, "format"), {})
            entries.append(_entry(0, id=_attr(seq, "id", ""), name=_attr(seq, "name", "FCPXML Timeline"),
                                  fps=fmt.get("rate"), width=fmt.get("width"), height=fmt.get("height")))
    return entries


# --------------------------------------------------------------------- prproj

def _prproj_timelines(p: Path) -> list[dict]:
    from .prproj import _load_root, _build_index, _Resolver, _t, _fps_from_track_group, _int

    root = _load_root(p)
    by_id, by_uid = _build_index(root)
    seqs = [el for el in root if el.tag == "Sequence"]
    out = []
    for i, seq in enumerate(seqs):
        name = _t(seq, "Name", "") or f"Sequence {i + 1}"
        fps = None
        width = height = None
        tg_box = seq.find("TrackGroups")
        if tg_box is not None:
            for tg in tg_box.findall("TrackGroup"):
                if _int(tg.get("Index", "0")) != 0:
                    continue
                second = tg.find("Second")
                vtg = by_uid.get(second.get("ObjectRef", "")) if second is not None else None
                if vtg is None and second is not None:
                    vtg = by_id.get(second.get("ObjectRef", ""))
                fps = _fps_from_track_group(vtg)
                if vtg is not None:
                    fr = _t(vtg, "FrameRect", "")
                    parts = [x.strip() for x in fr.split(",")] if fr else []
                    if len(parts) >= 4:
                        width, height = _int(parts[2]), _int(parts[3])
        out.append(_entry(i, id=seq.get("ObjectUID", "") or f"seq-{i}", name=name,
                          fps=(float(fps) if fps else None), width=width, height=height))
    return out


# --------------------------------------------------------------------- drt / drp

def _resolve_timelines(p: Path) -> list[dict]:
    from .resolve import (_seqcontainer_entries, _timeline_names_from_mediapool,
                          _parse_xml, _text, _hex_double, _dra_project)

    if p.is_dir():
        inner = _dra_project(p)
        if inner is None:
            return []
        p = inner
    if not zipfile.is_zipfile(p):
        return []
    out = []
    with zipfile.ZipFile(p) as z:
        names = _timeline_names_from_mediapool(z)
        for i, entry in enumerate(_seqcontainer_entries(z)):
            try:
                root = _parse_xml(z.read(entry))
                seq_id = ""
                ft = root.find(".//Sm2TiTrack")
                if ft is not None:
                    seq_id = _text(ft, "Sequence", "")
                fps = None
                for c in root.iter():
                    if c.tag in ("Sm2TiVideoClip", "Sm2TiAudioClip"):
                        r = _hex_double(_text(c, "MediaFrameRate", ""))
                        if r:
                            fps = float(r)
                            break
                nm = names.get(seq_id, "") or f"Timeline {i + 1}"
                out.append(_entry(i, id=seq_id or entry, name=nm, fps=fps))
            except Exception:
                continue
    return out


# --------------------------------------------------------------------- aaf

def _aaf_timelines(p: Path) -> list[dict]:
    try:
        import aaf2
    except Exception:
        return []
    out = []
    with aaf2.open(str(p), "r") as f:
        mobs = list(f.content.mobs)
        comps = [m for m in mobs if isinstance(m, aaf2.mobs.CompositionMob)]
        if not comps:
            comps = [m for m in mobs if getattr(m, "usage", None) == "Composition"]
        for i, c in enumerate(comps):
            out.append(_entry(i, id=str(c.mob_id), name=c.name or f"Composition {i + 1}"))
    return out


# --------------------------------------------------------------------- entry

def list_timelines(path, fmt: str | None = None) -> list[dict]:
    """枚举任意受支持输入里的时间线/序列/合成。"""
    from . import detect_format, normalize_format

    p = Path(path)
    if fmt is None:
        fmt = detect_format(p)
    f = normalize_format(fmt)

    if f == "xmeml":
        return _xmeml_timelines(p)
    if f == "fcpxml":
        return _fcpxml_timelines(p)
    if f == "prproj":
        return _prproj_timelines(p)
    if f in ("drt", "drp", "dra"):
        entries = _resolve_timelines(p)
        return entries or [_entry(0, name=p.stem)]
    if f == "aaf":
        entries = _aaf_timelines(p)
        return entries or [_entry(0, name=p.stem)]
    if f in ("jypack", "draft"):
        from . import jianying
        out = []
        for t in jianying.list_timelines(p):
            out.append(_entry(t.get("index", 0), id=t.get("timeline_id") or t.get("draft_id") or t.get("entry", ""),
                              name=t.get("name", ""), encrypted=t.get("encrypted", False),
                              entry=t.get("entry", ""), is_main=t.get("is_main", False)))
        return out
    if f in ("otio", "otioz"):
        name = p.stem
        try:
            from . import otio_json
            tl = otio_json.read(p)
            name = tl.name or name
        except Exception:
            pass
        return [_entry(0, id=p.name, name=name)]
    if f == "edl":
        title = p.stem
        try:
            raw = p.read_bytes()
            text = ""
            # 与 edl.read 的解码序列保持一致（GBK / cp1252 的 EDL 标题不乱码）
            for enc in ("utf-8-sig", "utf-8", "gb18030", "cp1252"):
                try:
                    text = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            for line in text.splitlines():
                if line.strip().upper().startswith("TITLE:"):
                    title = line.split(":", 1)[1].strip() or title
                    break
        except Exception:
            pass
        return [_entry(0, id=p.name, name=title)]
    return [_entry(0, name=p.stem)]


def parse_selection(selection, count: int) -> list[int]:
    """把 'all' / '0,2' / [0,2] / 0 解析成索引列表（去重、排序、越界报错）。"""
    if count <= 0:
        raise ValueError("输入中没有时间线")
    if selection is None or selection == "":
        return [0]
    if isinstance(selection, (list, tuple, set)):
        raw = [int(x) for x in selection]
    elif isinstance(selection, int):
        raw = [selection]
    else:
        s = str(selection).strip().lower()
        if s in ("all", "*"):
            return list(range(count))
        parts = [p.strip() for p in s.replace(";", ",").split(",") if p.strip() != ""]
        raw = []
        for part in parts:
            try:
                raw.append(int(part))
            except ValueError:
                raise ValueError(f"时间线选择无效: {selection!r}（用 all 或逗号分隔的序号）")
    out = []
    for i in raw:
        if i < 0 or i >= count:
            raise ValueError(f"时间线序号 {i} 超出范围（共 {count} 条，从 0 开始）")
        if i not in out:
            out.append(i)
    if not out:
        raise ValueError("未选择任何时间线")
    return sorted(out)
