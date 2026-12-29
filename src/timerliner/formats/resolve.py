"""DaVinci Resolve .drt / .drp 与 OTIO 互转。

格式事实（基于真实 19.1 导出样本核对）：
  - .drp / .drt 都是 ZIP，内部是 Resolve 数据库表的 XML 快照
  - SeqContainer/<uuid>.xml 描述时间线：VideoTrackVec / AudioTrackVec / SubtitleTrackVec
  - 轨道下 Items/Element 里是 Sm2TiVideoClip / Sm2TiAudioClip 等，字段 Name / Start / Duration /
    MediaStartTime / MediaFilePath / MediaFrameRate（小端 double 的十六进制）
  - MediaPool/**/MpFolder.xml 的 Sm2Timeline/Name 保存时间线名称

写入说明：可生成 .drt（SeqContainer XML 归档）；写 .drp 必须提供 --template-drp 模板工程，
在模板基础上替换时间线，否则 Resolve 不会接受（project.xml 等字段无法凭空构造）。
"""
from __future__ import annotations

import io
import re
import shutil
import struct
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import opentimelineio as otio

from ..pathspec import basename, local_path, sanitize_filename
from ..otio_utils import (
    item_duration_at,
    clip_url,
    new_clip,
    new_gap,
    new_track,
    set_timeline_rate,
    timeline_rate,
)
from ..timecode import fps_fraction
from .base import Options


def _parse_xml(data: bytes):
    """Resolve XML 含 <ListMgt::LmVersion> 这类双冒号标签，先规整再解析。"""
    if isinstance(data, bytes):
        text = data.decode("utf-8", "replace")
    else:
        text = data
    text = re.sub(r"<(/?)([A-Za-z0-9_]+)::([A-Za-z0-9_]+)", r"<\1\2__\3", text)
    return ET.fromstring(text)


def _text(el, name, default=""):
    if el is None:
        return default
    node = el.find(name)
    if node is None or node.text is None:
        return default
    return node.text.strip()


def _int(el, name, default=0):
    try:
        return int(float(_text(el, name, str(default)) or default))
    except (TypeError, ValueError):
        return default


def _hex_double(hexstr):
    if not hexstr:
        return None
    h = hexstr.strip()
    if len(h) < 16:
        return None
    try:
        v = struct.unpack("<d", bytes.fromhex(h[:16]))[0]
    except Exception:
        return None
    if 1.0 < v < 240.0:
        return v
    return None


def _double_hex(value: float) -> str:
    return struct.pack("<d", float(value)).hex() + "0" * 16


def _seqcontainer_entries(z: zipfile.ZipFile):
    names = [n for n in z.namelist()
             if n.lower().startswith("seqcontainer/") and n.lower().endswith(".xml")]
    names.sort()
    return names


def _dra_project(p) -> Path | None:
    """在 .dra 项目存档目录中找工程文件：优先根目录 project.drp，其次任意 .drp。"""
    p = Path(p)
    if not p.is_dir():
        return None
    cand = p / "project.drp"
    if cand.is_file():
        return cand
    for c in sorted(p.iterdir(), key=lambda x: x.name.lower()):
        if c.is_file() and c.suffix.lower() == ".drp":
            return c
    for c in sorted(p.rglob("*.drp")):
        if c.is_file():
            return c
    return None


def _dra_media_dir(p) -> Path | None:
    """.dra 里的媒体/代理目录（默认 MediaFiles）。"""
    p = Path(p)
    if not p.is_dir():
        return None
    for c in sorted(p.iterdir(), key=lambda x: x.name.lower()):
        if c.is_dir() and c.name.lower() in ("mediafiles", "media", "mediafiles_proxy", "proxy"):
            return c
    return None


def _media_index(media_dir: Path | None) -> dict[str, list[Path]]:
    """{小写文件名: [完整路径...]}，用于把工程里失效的绝对路径重链到 DRA 自带媒体。"""
    out: dict[str, list[Path]] = {}
    if not media_dir or not media_dir.is_dir():
        return out
    for f in sorted(media_dir.rglob("*")):
        if f.is_file():
            out.setdefault(f.name.lower(), []).append(f)
    return out


def dra_info(path) -> dict:
    """返回 .dra 存档概要（供 UI / 检查接口使用）。"""
    p = Path(path)
    proj = _dra_project(p)
    mdir = _dra_media_dir(p)
    entries: list[str] = []
    total = 0
    media_files: list[str] = []
    if mdir is not None:
        for f in sorted(mdir.rglob("*")):
            if f.is_file():
                media_files.append(str(f))
                total += f.stat().st_size
                try:
                    entries.append(f.relative_to(mdir).as_posix())
                except ValueError:
                    entries.append(f.name)
    return {
        "kind": "dra",
        "project": str(proj) if proj else "",
        "media_dir": str(mdir) if mdir else "",
        "media_entries": entries,
        "media_files": media_files,
        "media_count": len(media_files),
        "media_bytes": total,
        "has_media": bool(media_files),
    }


def _timeline_names_from_mediapool(z: zipfile.ZipFile):
    """返回 {sequence_db_id: timeline_name}。"""
    out = {}
    for n in z.namelist():
        if not n.lower().endswith("mpfolder.xml"):
            continue
        try:
            raw = z.read(n).decode("utf-8", "replace")
        except Exception:
            continue
        for m in re.finditer(r"<Sm2Timeline\b.*?</Sm2Timeline>", raw, re.S):
            block = m.group(0)
            name_m = re.search(r"<Name>(.*?)</Name>", block, re.S)
            seq_m = re.search(r"<Sm2Sequence\b[^>]*\bDbId=\"([^\"]+)\"", block)
            if seq_m:
                out[seq_m.group(1)] = (name_m.group(1).strip() if name_m else "")
    return out


def _sequence_fps_from_mediapool(z: zipfile.ZipFile) -> dict[str, float]:
    """返回 {sequence_db_id: fps}（取自 Sm2Sequence/<FrameRate>）。"""
    out: dict[str, float] = {}
    for n in z.namelist():
        if not n.lower().endswith("mpfolder.xml"):
            continue
        try:
            raw = z.read(n).decode("utf-8", "replace")
        except Exception:
            continue
        for m in re.finditer(r"<Sm2Sequence\b[^>]*\bDbId=\"([^\"]+)\"[^>]*>(.*?)</Sm2Sequence>", raw, re.S):
            sid, body = m.group(1), m.group(2)
            fr_m = re.search(r"<FrameRate>([^<]+)</FrameRate>", body)
            if fr_m:
                fps_val = _hex_double(fr_m.group(1))
                if fps_val:
                    out[sid] = fps_val
    return out


def read(path, opts: Options | None = None):
    opts = opts or Options()
    original = Path(path)
    p = original
    container = "xml"
    seq_xml_bytes = None
    timeline_name = ""
    seq_names: list[str] = []
    seq_fps_map: dict[str, float] = {}
    media_index: dict[str, list[Path]] | None = None
    dra_meta: dict | None = None

    # .dra 项目存档：目录里有 project.drp + MediaFiles/（媒体/代理）
    if p.is_dir():
        inner = _dra_project(p)
        if inner is None:
            raise ValueError(f"DRA 项目存档中没有 .drp 工程文件: {p}")
        mdir = _dra_media_dir(p)
        media_index = _media_index(mdir)
        dra_meta = {
            "dir": str(p),
            "project": str(inner),
            "media_dir": str(mdir) if mdir else "",
            "media_count": sum(len(v) for v in media_index.values()),
        }
        p = inner
        container = "dra"

    if zipfile.is_zipfile(p):
        if container == "xml":
            container = p.suffix.lower().lstrip(".") or "zip"
        with zipfile.ZipFile(p) as z:
            seq_names = _seqcontainer_entries(z)
            if not seq_names:
                raise ValueError("Resolve 归档中没有 SeqContainer/*.xml")
            idx = opts.timeline_index or 0
            chosen = seq_names[idx] if 0 <= idx < len(seq_names) else seq_names[0]
            seq_xml_bytes = z.read(chosen)
            names = _timeline_names_from_mediapool(z)
            seq_fps_map = _sequence_fps_from_mediapool(z)
    else:
        seq_xml_bytes = p.read_bytes()

    root = _parse_xml(seq_xml_bytes)
    if root.tag != "Sm2SequenceContainer":
        raise ValueError("不是 Resolve SeqContainer XML")

    # 找 sequence id → 时间线名称
    seq_id = ""
    first_track = root.find(".//Sm2TiTrack")
    if first_track is not None:
        seq_id = _text(first_track, "Sequence", "")
    if seq_names:
        timeline_name = names.get(seq_id, "")
    if not timeline_name:
        timeline_name = f"Timeline {opts.timeline_index + 1}"

    # 帧率：显式 opts.fps > Sm2Sequence/<FrameRate> > 第一个片段的 MediaFrameRate > 30
    rate = fps_fraction(opts.fps) if opts.fps else None
    if rate is None and seq_id in seq_fps_map:
        rate = fps_fraction(seq_fps_map[seq_id])
    if rate is None:
        for clip in root.iter():
            if clip.tag in ("Sm2TiVideoClip", "Sm2TiAudioClip"):
                r = _hex_double(_text(clip, "MediaFrameRate", ""))
                if r:
                    rate = fps_fraction(r)
                    break
    if rate is None:
        rate = fps_fraction(30)

    timeline = otio.schema.Timeline(name=timeline_name)
    set_timeline_rate(timeline, rate)
    timeline.metadata["resolve"] = {
        "container": container,
        "db_id": root.get("DbId", ""),
        "sequence_id": seq_id,
        "timeline_names": list(seq_names) if seq_names else [],
    }
    if dra_meta is not None:
        timeline.metadata["resolve"]["dra"] = dra_meta

    # 起点规整：Resolve 默认 01:00:00:00（如 90000 帧），写入 global_start_time 而非前导 Gap
    starts = []
    for sec_tag in ("VideoTrackVec", "AudioTrackVec", "SubtitleTrackVec"):
        sec = root.find(sec_tag)
        if sec is None:
            continue
        for elem in sec.findall("Element"):
            tr = elem.find("Sm2TiTrack")
            items_el = tr.find("Items") if tr is not None else None
            if items_el is None:
                continue
            for it in items_el:
                c = it[0] if len(it) else None
                if c is not None and "Clip" in c.tag:
                    starts.append(_int(c, "Start"))
    origin = min(starts) if starts and min(starts) > 0 else 0
    if origin > 0:
        timeline.global_start_time = otio.opentime.RationalTime(origin, rate)

    def build_section(section_tag: str, kind: str):
        section = root.find(section_tag)
        if section is None:
            return
        prefix = {"video": "V", "audio": "A", "text": "T"}[kind]
        for track_index, elem in enumerate(section.findall("Element"), start=1):
            tr = elem.find("Sm2TiTrack")
            if tr is None:
                continue
            track = new_track(_text(tr, "UserDefinedName", "") or f"{prefix}{track_index}", kind)
            items = []
            cur = origin
            items_el = tr.find("Items")
            if items_el is not None:
                for it in items_el:
                    c = it[0] if len(it) else None
                    if c is None:
                        continue
                    if "Clip" not in c.tag:
                        continue
                    start = _int(c, "Start")
                    dur = _int(c, "Duration")
                    src_start = _int(c, "MediaStartTime")
                    name = _text(c, "Name", "")
                    url = _text(c, "MediaFilePath", "") or None
                    original_url = url or ""
                    relinked = False
                    # DRA 项目存档自带媒体/代理：工程里的绝对路径失效时按文件名重链到 MediaFiles/
                    # （basename 同时认 / 与 \，macOS 上读 Windows 工程的 DRA 也能重链）
                    lp = local_path(url) if url else None
                    if url and media_index and (lp is None or not lp.exists()):
                        hits = media_index.get(basename(url).lower())
                        if hits:
                            url = str(hits[0])
                            relinked = True
                    if start > cur:
                        items.append((cur, new_gap(start - cur, rate)))
                    clip_kind = kind
                    if "Audio" in c.tag:
                        clip_kind = "audio"
                    elif "Subtitle" in c.tag:
                        clip_kind = "text"
                    clip = new_clip(
                        name, rate=rate, start=src_start, duration=dur, url=url,
                        media_kind=clip_kind,
                        metadata={"resolve": {"db_id": c.get("DbId", ""),
                                              "media_ref": _text(c, "MediaRef", ""),
                                              "media_file_path": url or "",
                                              "media_file_path_original": original_url,
                                              "relinked_from_dra": relinked}},
                    )
                    items.append((start, clip))
                    cur = max(cur, start + dur)
            for start, item in sorted(items, key=lambda x: x[0]):
                track.append(item)
            timeline.tracks.append(track)

    build_section("VideoTrackVec", "video")
    build_section("AudioTrackVec", "audio")
    build_section("SubtitleTrackVec", "text")
    return timeline


# ---------------------------------------------------------------------------
# 写入
# ---------------------------------------------------------------------------

def _container_xml(timeline, fps: Fraction, db_id: str, seq_id: str) -> bytes:
    root = ET.Element("Sm2SequenceContainer", {"DbId": db_id})
    ET.SubElement(root, "FieldsBlob")
    video_vec = ET.SubElement(root, "VideoTrackVec")
    audio_vec = ET.SubElement(root, "AudioTrackVec")
    subtitle_vec = ET.SubElement(root, "SubtitleTrackVec")
    ET.SubElement(root, "DbSavedTime").text = "0"

    def walk(track):
        cur = 0
        for item in track:
            if isinstance(item, otio.schema.Transition):
                continue
            dur = item_duration_at(item, fps) if item.source_range else 0
            yield cur, item, dur
            cur += dur

    def add_track(vec_el, track, kind):
        te = ET.SubElement(vec_el, "Element")
        tr = ET.SubElement(te, "Sm2TiTrack", {"DbId": str(uuid.uuid4())})
        ET.SubElement(tr, "FieldsBlob")
        ET.SubElement(tr, "Type").text = "1" if kind == "audio" else "0"
        ET.SubElement(tr, "SubType").text = "0"
        ET.SubElement(tr, "Flags").text = "0"
        ET.SubElement(tr, "Sequence").text = seq_id
        items_el = ET.SubElement(tr, "Items")
        for start, item, dur in walk(track):
            if isinstance(item, otio.schema.Gap) or not isinstance(item, otio.schema.Clip):
                continue
            tag = "Sm2TiAudioClip" if kind == "audio" else "Sm2TiVideoClip"
            ie = ET.SubElement(items_el, "Element")
            c = ET.SubElement(ie, tag, {"DbId": str(uuid.uuid4())})
            ET.SubElement(c, "FieldsBlob")
            ET.SubElement(c, "PrettyType")
            ET.SubElement(c, "Name").text = item.name or ""
            ET.SubElement(c, "Start").text = str(start)
            ET.SubElement(c, "Duration").text = str(dur)
            ET.SubElement(c, "LinkedItemSync")
            ET.SubElement(c, "WasDisbanded").text = "false"
            ET.SubElement(c, "MarkersBA")
            ET.SubElement(c, "UiMemento").text = "0"
            ET.SubElement(c, "Flags").text = "0"
            ET.SubElement(c, "PriorityIndex").text = "0"
            ET.SubElement(c, "EffectFiltersBA")
            ET.SubElement(c, "ImportExportMetadataBA")
            ET.SubElement(c, "RenderTextEnabled").text = "true"
            ET.SubElement(c, "RenderTextGanged").text = "true"
            ET.SubElement(c, "RenderTextPrefixed").text = "true"
            ET.SubElement(c, "In")
            ET.SubElement(c, "MixedFrameRateAlignment").text = "0"
            ET.SubElement(c, "MediaRef").text = str(uuid.uuid4())
            ET.SubElement(c, "MediaStartTime").text = str(int(round(item.source_range.start_time.value)) if item.source_range else 0)
            url = clip_url(item)
            ET.SubElement(c, "MediaFilePath").text = url or ""
            ET.SubElement(c, "MediaReelNumber")
            ET.SubElement(c, "MediaFrameRate").text = _double_hex(float(fps))
            ET.SubElement(c, "MediaTimemapBA")
        ET.SubElement(tr, "UserDefinedName").text = track.name or ""
        ET.SubElement(tr, "LayersVec")

    for t in timeline.tracks:
        if t.kind == otio.schema.TrackKind.Audio:
            add_track(audio_vec, t, "audio")
        else:
            add_track(video_vec, t, "video")

    ET.indent(root, space=" ")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8")


def _mpfolder_xml(name: str, seq_id: str) -> bytes:
    root = ET.Element("Sm2MpFolder", {"DbId": str(uuid.uuid4())})
    ET.SubElement(root, "Name").text = "Master"
    h = ET.SubElement(root, "TimelineSharedHandle")
    tl = ET.SubElement(h, "Sm2Timeline", {"DbId": str(uuid.uuid4())})
    ET.SubElement(tl, "Name").text = name
    sq = ET.SubElement(tl, "Sequence")
    ET.SubElement(sq, "Sm2Sequence", {"DbId": seq_id})
    ET.indent(root, space=" ")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8")


def _write_template_drp(out_file: Path, template: Path, xml_bytes: bytes, seq_id: str):
    """在模板 DRP 基础上替换 SeqContainer，写出可被 Resolve 接受的工程文件。"""
    out_file.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(template) as zin, zipfile.ZipFile(out_file, "w", zipfile.ZIP_DEFLATED) as zout:
        replaced = False
        for info in zin.infolist():
            data = zin.read(info.filename)
            low = info.filename.replace("\\", "/").lower()
            if low.startswith("seqcontainer/") and low.endswith(".xml"):
                if not replaced:
                    zout.writestr(f"SeqContainer/{seq_id}.xml", xml_bytes)
                    replaced = True
                continue
            zout.writestr(info, data)
        if not replaced:
            zout.writestr(f"SeqContainer/{seq_id}.xml", xml_bytes)


def _timeline_media_urls(timeline) -> list[tuple[str, Path]]:
    """时间线引用到的本地媒体：``[(原 url, 本机路径)]``。

    file URL / 盘符 / UNC 统一走 ``pathspec.local_path`` 换算；换不成局部路径的（http(s) 等）跳过。
    """
    out: list[tuple[str, Path]] = []
    seen: set[str] = set()
    for clip in timeline.find_children(otio.schema.Clip):
        u = clip_url(clip)
        if not u:
            continue
        key = str(u).lower()
        if key in seen:
            continue
        p = local_path(u)
        if p is None:
            continue
        seen.add(key)
        out.append((str(u), p))
    return out


def write(timeline, path, opts: Options | None = None):
    opts = opts or Options()
    out = Path(path)
    rate = timeline_rate(timeline)
    seq_id = str(uuid.uuid4())
    db_id = str(uuid.uuid4())
    xml_bytes = _container_xml(timeline, fps_fraction(rate), db_id, seq_id)
    suffix = out.suffix.lower()

    out.parent.mkdir(parents=True, exist_ok=True)
    if suffix in (".drp", ".dra"):
        if not opts.template:
            raise ValueError(
                f"写出 {suffix} 需要 --template-drp 指向一个真实 Resolve 工程导出文件："
                "OTIO 无法凭空构造 project.xml / MediaPool 等 Resolve 专有数据。"
                "可改用 .drt 输出，或先 drp→otio 保留模板。"
            )
        template = Path(opts.template)
        if not template.is_file():
            raise FileNotFoundError(f"模板 DRP 不存在: {template}")
        if suffix == ".drp":
            _write_template_drp(out, template, xml_bytes, seq_id)
            return
        # .dra：目录形式（project.drp + MediaFiles/），复制引用到的本地媒体
        out.mkdir(parents=True, exist_ok=True)
        media_dir = out / "MediaFiles"
        if opts.copy_media:
            media_dir.mkdir(parents=True, exist_ok=True)
            copied: dict[str, Path] = {}
            for url, src in _timeline_media_urls(timeline):
                if not src.is_file():
                    continue
                dst = media_dir / sanitize_filename(src.name)
                n = 1
                while dst.exists() and dst.stat().st_size != src.stat().st_size and dst.stem != src.stem:
                    dst = media_dir / f"{sanitize_filename(src.stem)}_{n}{src.suffix}"
                    n += 1
                try:
                    if not dst.exists():
                        shutil.copy2(src, dst)
                except OSError:
                    continue
                copied[url.lower()] = dst
            if copied:
                # MediaFiles 里有了素材：把工程里的 MediaFilePath 改到 MediaFiles 的绝对路径，
                # 这样 Resolve 打开 .dra 时能直接找到随包素材，而不是指向原机器路径。
                doc = otio.adapters.read_from_string(
                    otio.adapters.write_to_string(timeline), "otio_json")
                for clip in doc.find_children(otio.schema.Clip):
                    u = clip_url(clip)
                    dst = copied.get(str(u).lower()) if u else None
                    if dst is None:
                        continue
                    try:
                        clip.media_reference.target_url = str(dst)
                    except Exception:  # noqa: BLE001
                        pass
                    try:
                        mr = clip.media_references
                        if mr:
                            for ref in mr.values():
                                if getattr(ref, "target_url", ""):
                                    ref.target_url = str(dst)
                    except Exception:  # noqa: BLE001
                        pass
                xml_bytes = _container_xml(doc, fps_fraction(rate), db_id, seq_id)
        _write_template_drp(out / "project.drp", template, xml_bytes, seq_id)
        return

    # .drt / .zip：写 Resolve 时间线归档
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"SeqContainer/{seq_id}.xml", xml_bytes)
        z.writestr("MediaPool/Master/MpFolder.xml", _mpfolder_xml(timeline.name or "Timeline", seq_id))
