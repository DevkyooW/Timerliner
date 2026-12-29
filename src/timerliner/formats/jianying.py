"""剪映 .jypack 容器读取、剪映草稿 (draft_content.json) → OTIO，以及 XML 提取。

.jypack 事实（剪映专业版「备份至本地 → 备份草稿及素材」）：
  - JY/ZIP 容器：ZIP 的签名被替换为 JY（JY\\x03\\x04 / JY\\x01\\x02 / JY\\x05\\x06 / JY\\x06\\x06 / JY\\x06\\x07）
  - 还原签名后是标准 ZIP，含 draft_content.json、draft_meta_info.json、媒体文件等
  - draft_content.json 在剪映 6.0+ 可能加密，需剪映本机 videoeditor.dll 解密；本工具仅支持明文 JSON
  - 草稿素材路径可能形如 ##_draftpath_placeholder_<id>_##\\media\\x.mp4
"""
from __future__ import annotations

import base64
import io
import json
import re
import uuid
import zipfile
from pathlib import Path, PurePosixPath

import opentimelineio as otio

from ..pathspec import basename, safe_join, sanitize_filename
from ..otio_utils import (
    new_clip,
    new_gap,
    new_track,
    set_timeline_rate,
    timeline_rate,
)
from ..timecode import fps_fraction
from .base import Options

JY_SIGNATURES = {
    b"JY\x03\x04": b"PK\x03\x04",
    b"JY\x01\x02": b"PK\x01\x02",
    b"JY\x05\x06": b"PK\x05\x06",
    b"JY\x06\x06": b"PK\x06\x06",
    b"JY\x06\x07": b"PK\x06\x07",
}
PLACEHOLDER = re.compile(r"^##_draftpath_placeholder_[^#]+_##[\\/](.+)$", re.I)
TAG_RE = re.compile(r"<[^>]+>")
MAX_BYTES = 2 * 1024 * 1024 * 1024
MEDIA_EXTS = {
    ".mp4", ".mov", ".mkv", ".avi", ".wmv", ".flv", ".webm", ".m4v", ".mpg", ".mpeg", ".ts",
    ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma",
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tiff", ".tif",
}


class EncryptedDraftError(ValueError):
    pass


# ---------------------------------------------------------------------------
# JY/ZIP 容器
# ---------------------------------------------------------------------------

def decode_jy_container(payload: bytes) -> tuple[bytes, dict]:
    """把 JY/ZIP 还原成标准 ZIP。返回 (zip_bytes, 签名计数)。"""
    if len(payload) > MAX_BYTES:
        raise ValueError(".jypack 超过 2 GiB 安全上限")
    counts = {}
    decoded = payload
    for src, dst in JY_SIGNATURES.items():
        n = decoded.count(src)
        if n:
            decoded = decoded.replace(src, dst)
            counts[src.hex().upper()] = n
    if not decoded.startswith(b"PK\x03\x04"):
        raise ValueError("不是受支持的 JY/ZIP 容器（文件头既不是 PK 也不是 JY）")
    return decoded, counts


def _decode_zip_name(raw: bytes) -> str:
    """ZIP 条目名原始字节 → 字符串：UTF-8 优先，GB18030 兜底（中文 Windows 工具打的包），再退回 cp437。"""
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("cp437", "replace")


def _safe_zip_names(z: zipfile.ZipFile):
    names = {}
    total = 0
    for info in z.infolist():
        raw = info.filename.replace("\\", "/")
        p = PurePosixPath(raw)
        if p.is_absolute() or ".." in p.parts:
            raise ValueError("包内存在不安全路径: " + info.filename)
        if info.flag_bits & 0x1:
            raise ValueError("不支持 ZIP 层加密条目: " + info.filename)
        total += info.file_size
        if total > MAX_BYTES:
            raise ValueError("解压后内容超过 2 GiB 安全上限")
        if info.flag_bits & 0x800:
            norm = info.filename  # 已按 UTF-8 正确解码，不要再猜编码
        else:
            try:
                norm = _decode_zip_name(info.filename.encode("cp437"))
            except UnicodeEncodeError:
                norm = info.filename
        norm = norm.replace("\\", "/")
        names[norm] = info.filename
    return names, total


def is_zip_payload(payload: bytes) -> bool:
    return payload.startswith(b"PK\x03\x04") or payload.startswith(b"JY\x03\x04")


def open_zip_from_payload(payload: bytes) -> tuple[zipfile.ZipFile, dict, dict]:
    decoded, sig_counts = decode_jy_container(payload)
    z = zipfile.ZipFile(io.BytesIO(decoded))
    names, total = _safe_zip_names(z)
    return z, names, {"jy_signature_counts": sig_counts, "unpacked_size": total}


# ---------------------------------------------------------------------------
# 草稿 JSON
# ---------------------------------------------------------------------------

def _clean_path(value: str) -> str:
    if not value:
        return ""
    m = PLACEHOLDER.match(value)
    if m:
        return m.group(1).replace("\\", "/")
    return value.replace("\\", "/")


# 剪映 6.0+ 草稿加密（AES-256-GCM，密钥/IV 夹带在密文 base64 文本自身的 12 个固定偏移里）
_ENCRYPT_OFFSETS = (0x00, 0x07, 0x14, 0x21, 0x28, 0x2F, 0x3B, 0x42, 0x4C, 0x59, 0x63, 0x7F)


def decode_encrypted_draft(payload: bytes) -> bytes | None:
    """尝试按剪映加密草稿算法解密。成功返回明文 JSON bytes；不是该加密格式返回 None。"""
    if not payload:
        return None
    if payload.lstrip()[:1] == b"{":
        return None
    try:
        text = payload.decode("latin1").strip()
        if len(text) < 131:
            return None
        key = "".join(text[o:o + 4] for o in _ENCRYPT_OFFSETS[:8]).encode("latin1")
        iv = "".join(text[o:o + 4] for o in _ENCRYPT_OFFSETS[8:]).encode("latin1")
        ranges = [(o, o + 4) for o in _ENCRYPT_OFFSETS]
        stripped = "".join(c for i, c in enumerate(text) if not any(a <= i < b for a, b in ranges))
        raw = base64.b64decode(stripped)
        if len(raw) <= 16:
            return None
        ct, tag = raw[:-16], raw[-16:]
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        plain = AESGCM(key).decrypt(iv, ct + tag, None)
        return plain
    except Exception:
        return None


def _decrypt_payload(payload: bytes) -> bytes:
    """明文直接返回；剪映加密草稿解码为明文；都失败返回原始 payload。"""
    if payload.lstrip()[:1] == b"{":
        return payload
    plain = decode_encrypted_draft(payload)
    return plain if plain is not None else payload


def _read_json_from_payload(payload: bytes):
    payload = _decrypt_payload(payload)
    for enc in ("utf-8-sig", "utf-8"):
        try:
            text = payload.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = payload.decode("utf-8", errors="replace")
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise EncryptedDraftError(
            "draft_content.json 不是明文 JSON（剪映 6.0+ 可能已加密）。"
            "需用剪映本机 videoeditor.dll 解密，或导出为 OTIOZ / 老版本明文草稿。"
        ) from exc
    if not isinstance(obj, dict):
        raise ValueError("draft_content.json 顶层必须是对象")
    return obj


def _draft_entries(names) -> list[str]:
    """列出容器内所有草稿 JSON 条目（每个条目视为一条时间线）。"""
    contents = [n for n in names if n.lower().endswith("draft_content.json")]
    infos = [n for n in names if n.lower().endswith("draft_info.json")]
    if contents:
        dirs = {n.rsplit("/", 1)[0] if "/" in n else "" for n in contents}
        infos = [n for n in infos if (n.rsplit("/", 1)[0] if "/" in n else "") not in dirs]
    cands = contents + infos
    cands.sort(key=lambda n: (n.count("/"), n.lower()))
    return cands


def _is_media_entry(name: str) -> bool:
    low = name.lower()
    if low.endswith((".json", ".xml", ".txt", ".cfg", ".ini", ".log")):
        return False
    return PurePosixPath(low).suffix in MEDIA_EXTS


def _load_draft_entry(z: zipfile.ZipFile, names: dict, entry: str):
    info = z.getinfo(names[entry])
    if info.file_size > 256 * 1024 * 1024:
        raise ValueError("草稿 JSON 超过 256 MiB 安全上限")
    return _read_json_from_payload(z.read(info))


def _load_from_zip(z: zipfile.ZipFile, names: dict, index: int = 0):
    cand = _draft_entries(names)
    if not cand:
        raise ValueError("压缩包中没有 draft_content.json / draft_info.json")
    if index < 0 or index >= len(cand):
        raise ValueError(f"jypack 中共有 {len(cand)} 条时间线，序号 {index} 超出范围")
    return _load_draft_entry(z, names, cand[index])


def is_draft_folder(path) -> bool:
    """是否为剪映工程草稿文件夹（含 draft_content.json 或 Timelines/project.json）。"""
    p = Path(path)
    if not p.is_dir():
        return False
    if (p / "draft_content.json").is_file() or (p / "draft_info.json").is_file():
        return True
    if (p / "Timelines" / "project.json").is_file():
        return True
    return False


def _draft_folder_timelines(p: Path) -> list[dict]:
    """剪映工程草稿文件夹里的时间线列表。

    多时间线草稿（剪映 11+/12+）：``Timelines/project.json`` 描述时间线清单，
    每条时间线内容在 ``Timelines/<id>/draft_content.json``（通常为加密草稿，可离线解密）。
    单时间线草稿：根目录的 ``draft_content.json``。
    """
    out: list[dict] = []
    proj_path = p / "Timelines" / "project.json"
    proj = None
    if proj_path.is_file():
        try:
            proj = json.loads(proj_path.read_text(encoding="utf-8-sig"))
        except Exception:
            proj = None
    if isinstance(proj, dict) and proj.get("timelines"):
        main_id = str(proj.get("main_timeline_id") or "")
        for i, item in enumerate(proj["timelines"]):
            if not isinstance(item, dict):
                continue
            tid = str(item.get("id") or "")
            name = str(item.get("name") or f"时间线 {i + 1}")
            entry = p / "Timelines" / tid / "draft_content.json"
            if not entry.is_file():
                alt = p / "Timelines" / tid / "draft_info.json"
                entry = alt if alt.is_file() else entry
            out.append({
                "index": i, "name": name, "entry": str(entry), "timeline_id": tid,
                "is_main": bool(tid) and tid == main_id,
                "deleted": bool(item.get("is_marked_delete")),
            })
        return out
    if (p / "draft_content.json").is_file() or (p / "draft_info.json").is_file():
        f = (p / "draft_content.json") if (p / "draft_content.json").is_file() else (p / "draft_info.json")
        name = p.name
        meta = p / "draft_meta_info.json"
        if meta.is_file():
            try:
                mobj = _read_json_from_payload(meta.read_bytes())
                if mobj.get("draft_name"):
                    name = str(mobj["draft_name"])
            except Exception:
                pass
        return [{"index": 0, "name": name, "entry": str(f), "timeline_id": "", "is_main": True}]
    # 兜底：任意子目录
    found = sorted(p.rglob("draft_content.json")) or sorted(p.rglob("draft_info.json"))
    for i, f in enumerate(found):
        out.append({"index": i, "name": f.parent.name or f"Timeline {i + 1}",
                    "entry": str(f), "timeline_id": "", "is_main": i == 0})
    return out


def list_timelines(path) -> list[dict]:
    """列出 .jypack / .zip / 剪映草稿文件夹中的时间线。"""
    p = Path(path)
    if p.is_dir():
        out: list[dict] = []
        for i, info in enumerate(_draft_folder_timelines(p)):
            try:
                entry = Path(info["entry"])
                draft = _read_json_from_payload(entry.read_bytes()) if entry.is_file() else {}
                name = draft.get("name") or info.get("name") or f"Timeline {i + 1}"
                enc = False
            except EncryptedDraftError:
                draft, name, enc = {}, info.get("name") or f"Timeline {i + 1}", True
            except Exception:
                draft, name, enc = {}, info.get("name") or f"Timeline {i + 1}", False
            item = dict(info)
            item.update({"index": i, "name": str(name),
                         "draft_id": draft.get("id", "") if draft else "", "encrypted": enc})
            # 加密草稿已能离线解密时标记为可读
            if enc and info.get("entry") and Path(info["entry"]).is_file():
                if decode_encrypted_draft(Path(info["entry"]).read_bytes()) is not None:
                    item["encrypted"] = False
            out.append(item)
        return out
    payload = p.read_bytes()
    if p.suffix.lower() == ".json":
        draft = _read_json_from_payload(payload)
        return [{"index": 0, "name": str(draft.get("name") or p.stem), "entry": p.name,
                 "draft_id": draft.get("id", ""), "encrypted": False}]
    if is_zip_payload(payload):
        z, names, _meta = open_zip_from_payload(payload)
        out = []
        for i, entry in enumerate(_draft_entries(names)):
            try:
                draft = _load_draft_entry(z, names, entry)
                name = draft.get("name") or f"Timeline {i + 1}"
                enc = False
            except EncryptedDraftError:
                draft, name, enc = {}, f"Timeline {i + 1}", True
            out.append({"index": i, "name": str(name), "entry": entry,
                        "draft_id": draft.get("id", "") if draft else "", "encrypted": enc})
        return out
    raise ValueError("无法识别的剪映草稿/包格式（需要 .jypack / .zip / draft_content.json / 目录）")


def load_draft(path, index: int = 0) -> tuple[dict, dict]:
    """读取剪映草稿。返回 (draft_json, info)。

    path 可为：.jypack / .zip / draft_content.json / draft_info.json / 草稿目录。
    index：多时间线容器中选择第 index 条（按路径排序）。
    info: {"container": "jypack"|"zip"|"dir"|"json", "entries": [...], "jy": {...}, "zip": ZipFile|None,
           "timeline_index": int, "timeline_count": int, "draft_entry": str}
    """
    p = Path(path)
    if p.is_dir():
        drafts = list_timelines(p)
        if not drafts:
            raise FileNotFoundError(f"目录中没有 draft_content.json: {p}")
        if index < 0 or index >= len(drafts):
            raise ValueError(f"目录中共有 {len(drafts)} 条时间线，序号 {index} 超出范围")
        f = Path(drafts[index]["entry"])
        draft = _read_json_from_payload(f.read_bytes())
        if not draft.get("name"):
            draft["_timeline_name"] = drafts[index].get("name") or p.name
        return draft, {
            "container": "dir", "entries": [], "timeline_index": index,
            "timeline_count": len(drafts), "draft_entry": str(f),
            "timeline_name": drafts[index].get("name") or p.name,
        }
    payload = p.read_bytes()
    if p.suffix.lower() == ".json":
        if index not in (0, None):
            raise ValueError("单个 JSON 草稿只有 1 条时间线")
        return _read_json_from_payload(payload), {
            "container": "json", "entries": [], "timeline_index": 0, "timeline_count": 1,
            "draft_entry": p.name,
        }
    if is_zip_payload(payload):
        z, names, meta = open_zip_from_payload(payload)
        entries = _draft_entries(names)
        draft = _load_from_zip(z, names, index)
        return draft, {"container": "jypack" if p.suffix.lower() == ".jypack" else "zip",
                       "entries": sorted(names), "jy": meta, "zip": z,
                       "timeline_index": index, "timeline_count": len(entries),
                       "draft_entry": entries[index]}
    raise ValueError("无法识别的剪映草稿/包格式（需要 .jypack / .zip / draft_content.json / 目录）")


# ---------------------------------------------------------------------------
# 草稿 -> OTIO
# ---------------------------------------------------------------------------

def _text_from_material(mat: dict) -> str:
    content = mat.get("content")
    if isinstance(content, str):
        try:
            obj = json.loads(content)
            if isinstance(obj, dict) and isinstance(obj.get("text"), str):
                return obj["text"]
        except Exception:
            pass
        return TAG_RE.sub("", content)
    if isinstance(content, dict):
        return str(content.get("text", ""))
    return str(mat.get("text") or "")


def draft_to_timeline(draft: dict, opts: Options | None = None):
    opts = opts or Options()
    fps = fps_fraction(opts.fps or draft.get("fps") or 30)
    # 剪映时间单位是微秒；换算到帧
    def to_frames(us):
        try:
            return int(round(float(us) / 1_000_000.0 * float(fps)))
        except Exception:
            return 0

    timeline = otio.schema.Timeline(name=draft.get("name") or draft.get("_timeline_name") or "Jianying Draft")
    set_timeline_rate(timeline, fps)
    canvas = draft.get("canvas_config") or {}
    timeline.metadata["jianying"] = {
        "canvas": {
            "ratio": canvas.get("ratio", "16:9"),
            "width": int(canvas.get("width") or 1920),
            "height": int(canvas.get("height") or 1080),
        },
        "draft_id": draft.get("id", ""),
        "duration_us": draft.get("duration", 0),
    }
    if draft.get("platform"):
        timeline.metadata["jianying"]["platform"] = draft.get("platform")

    materials = draft.get("materials") or {}

    def find_material(mid):
        for key in ("videos", "audios", "texts", "stickers", "images", "effects"):
            for mat in materials.get(key, []) or []:
                if isinstance(mat, dict) and mat.get("id") == mid:
                    return key, mat
        return None, {}

    tracks = draft.get("tracks") or []
    counts = {"video": 0, "audio": 0, "text": 0}
    for tr in tracks:
        ttype = str(tr.get("type", "video")).lower()
        if ttype in ("text", "subtitle"):
            kind = "video"
            counts["text"] += 1
            name = tr.get("name") or f"T{counts['text']}"
            default_media = "text"
        elif ttype == "audio":
            kind = "audio"
            counts["audio"] += 1
            name = tr.get("name") or f"A{counts['audio']}"
            default_media = "audio"
        else:
            kind = "video"
            counts["video"] += 1
            name = tr.get("name") or f"V{counts['video']}"
            default_media = "video"

        track = new_track(name, kind)
        cur = 0
        segments = tr.get("segments") or []
        # 按 target_timerange 排序，保证顺序一致
        segments = sorted(segments, key=lambda s: (s.get("target_timerange") or {}).get("start", 0))
        for seg in segments:
            tt = seg.get("target_timerange") or {}
            st = to_frames(tt.get("start", 0))
            du = to_frames(tt.get("duration", 0))
            if du <= 0:
                continue
            if st > cur:
                track.append(new_gap(st - cur, fps))
            mid = seg.get("material_id", "")
            mkey, mat = find_material(mid)
            mtype = default_media
            url = None
            text = ""
            md = {"jianying": {"material_id": mid, "segment_id": seg.get("id", "")}}
            if ttype in ("text", "subtitle") or mkey == "texts":
                mtype = "text"
                text = _text_from_material(mat) if mat else ""
                md["jianying"]["text"] = text
                for k_src, k_dst in (("font_size", "font_size"), ("alignment", "alignment")):
                    if mat and mat.get(k_src) is not None:
                        md["jianying"][k_dst] = mat.get(k_src)
                name_clip = text[:40] or seg.get("name", "") or "Text"
            else:
                path_val = _clean_path(str(mat.get("path") or mat.get("file_path") or "")) if mat else ""
                url = path_val or None
                mtype = "audio" if (mkey == "audios" or kind == "audio") else "video"
                name_clip = (mat.get("name") if mat else "") or seg.get("name", "") or Path(path_val).name or "Clip"
                md["jianying"]["path"] = path_val
                if seg.get("speed") is not None:
                    md["jianying"]["speed"] = seg.get("speed")
                src = seg.get("source_timerange") or {}
                if src:
                    md["jianying"]["source_start_us"] = src.get("start", 0)
                    md["jianying"]["source_duration_us"] = src.get("duration", 0)
            src_start = 0
            src = seg.get("source_timerange") or {}
            if src and mtype != "text":
                src_start = to_frames(src.get("start", 0))
            clip = new_clip(name_clip, rate=fps, start=src_start, duration=du, url=url,
                            media_kind=mtype, metadata=md)
            track.append(clip)
            cur = st + du
        timeline.tracks.append(track)
    return timeline


# ---------------------------------------------------------------------------
# 读取入口 + 检查 + 提取
# ---------------------------------------------------------------------------

def read(path, opts: Options | None = None):
    opts = opts or Options()
    idx = getattr(opts, "jypack_timeline", 0)
    try:
        idx = int(idx or 0)
    except (TypeError, ValueError):
        idx = 0
    draft, info = load_draft(path, idx)
    tl = draft_to_timeline(draft, opts)
    if info.get("container") in ("jypack", "zip"):
        ob = dict(tl.metadata.get("otio_bridge") or {})
        ob.setdefault("source_archive", str(Path(path).resolve()))
        tl.metadata["otio_bridge"] = ob
    return tl


def _timeline_summary(draft: dict) -> dict:
    return {
        "draft_id": draft.get("id", ""),
        "name": draft.get("name", ""),
        "duration_us": draft.get("duration", 0),
        "fps": draft.get("fps"),
        "canvas": draft.get("canvas_config") or {},
        "track_count": len(draft.get("tracks") or []),
        "material_counts": {k: len(v) for k, v in (draft.get("materials") or {}).items()
                            if isinstance(v, list) and v},
        "timeline_encrypted": False,
    }


def _draft_folder_media_files(p: Path) -> list[Path]:
    """草稿文件夹内打包/自带的媒体文件（Resources、Timelines、附件目录等）。"""
    out: list[Path] = []
    skip_dirs = {".backup", ".agent", "common_attachment"}
    for f in p.rglob("*"):
        try:
            if not f.is_file():
                continue
            if any(part in skip_dirs for part in f.parts):
                continue
            if f.suffix.lower() not in MEDIA_EXTS:
                continue
            out.append(f)
        except OSError:
            continue
    out.sort(key=lambda x: str(x).lower())
    return out


def inspect_jypack(path) -> dict:
    p = Path(path)
    if p.is_dir():
        tls = list_timelines(p)
        files = _draft_folder_media_files(p)
        result = {
            "schema": "otio-bridge.jypack-inspect/v1", "path": str(p.resolve()),
            "size": 0, "kind": "draft_folder",
            "container": {
                "entry_count": len(files),
                "unpacked_size": sum(f.stat().st_size for f in files if f.exists()),
                "crc_valid": True,
                "entries": [str(f.relative_to(p)) for f in files[:200]],
                "xml_entries": [],
                "media_entries": [str(f.relative_to(p)) for f in files[:200]],
                "has_media": bool(files),
                "media_count": len(files),
                "has_timelines_project": (p / "Timelines" / "project.json").is_file(),
            },
            "timelines": tls,
            "timeline_count": len(tls),
            "timeline": {},
        }
        if tls:
            try:
                draft, _ = load_draft(p, 0)
                result["timeline"] = _timeline_summary(draft)
            except Exception as exc:  # noqa: BLE001
                result["timeline"] = {"timeline_encrypted": True, "error": str(exc)[:300]}
        return result

    payload = p.read_bytes()
    result = {"schema": "otio-bridge.jypack-inspect/v1", "path": str(p.resolve()),
              "size": len(payload), "container": {}}
    if not is_zip_payload(payload):
        raise ValueError("不是 JY/ZIP 容器")
    z, names, meta = open_zip_from_payload(payload)
    bad = z.testzip()
    media_entries = sorted(n for n in names if _is_media_entry(n))
    result["container"] = {
        "entry_count": len(names),
        "unpacked_size": meta["unpacked_size"],
        "crc_valid": bad is None,
        "jy_signature_counts": meta["jy_signature_counts"],
        "entries": sorted(names),
        "xml_entries": sorted(n for n in names if n.lower().endswith(".xml")),
        "media_entries": media_entries,
        "has_media": bool(media_entries),
        "media_count": len(media_entries),
    }
    entries = _draft_entries(names)
    timelines = []
    for i, entry in enumerate(entries):
        try:
            draft = _load_draft_entry(z, names, entry)
            timelines.append({
                "index": i, "name": draft.get("name") or f"Timeline {i + 1}",
                "entry": entry, "draft_id": draft.get("id", ""), "encrypted": False,
            })
        except EncryptedDraftError:
            timelines.append({
                "index": i, "name": f"Timeline {i + 1}",
                "entry": entry, "draft_id": "", "encrypted": True,
            })
    result["timelines"] = timelines
    result["timeline_count"] = len(timelines)
    try:
        draft = _load_from_zip(z, names, 0)
        result["timeline"] = _timeline_summary(draft)
    except EncryptedDraftError:
        result["timeline"] = {"timeline_encrypted": True}
    return result


# ---------------------------------------------------------------------------
# 时间线素材提取（jypack → xml 时按时间线输出 <timelineName>_clips）
# ---------------------------------------------------------------------------

def draft_media_paths(draft: dict) -> list[str]:
    """草稿引用到的媒体相对路径（已去掉占位符前缀）。"""
    mats = draft.get("materials") or {}
    paths: list[str] = []
    for key in ("videos", "audios", "images", "stickers"):
        for mat in mats.get(key, []) or []:
            if not isinstance(mat, dict):
                continue
            raw = str(mat.get("path") or mat.get("file_path") or "")
            val = _clean_path(raw)
            if val and val not in paths:
                paths.append(val)
    return paths


def _match_media_entries(draft: dict, names: dict) -> list[str]:
    wanted = draft_media_paths(draft)
    matched: list[str] = []
    for target in wanted:
        t = target.lower().lstrip("/")
        base = PurePosixPath(t).name
        hit = None
        for n in names:
            nl = _clean_path(n).lower().lstrip("/")
            raw = n.lower().lstrip("/")
            if nl == t or raw == t or raw.endswith("/" + t) or nl.endswith("/" + t):
                hit = n
                break
        if hit is None and base:
            for n in names:
                if PurePosixPath(n.lower()).name == base:
                    hit = n
                    break
        if hit and hit not in matched:
            matched.append(hit)
    return matched


def extract_media_for_draft(path, draft: dict, out_dir, index: int = 0) -> list[dict]:
    """只把某条时间线引用到的素材解到 out_dir（扁平化文件名，重名加 _n）。"""
    p = Path(path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written: list[dict] = []

    if p.is_dir():
        # 1) 草稿文件夹内自带/打包的媒体（Resources、Timelines 下的附件等）
        files = _draft_folder_media_files(p)
        seen_names = set()
        for f in files:
            target = out / sanitize_filename(f.name)
            n = 1
            while target.exists() or target.name.lower() in seen_names:
                target = out / f"{f.stem}_{n}{f.suffix}"
                n += 1
            seen_names.add(target.name.lower())
            target.write_bytes(f.read_bytes())
            written.append({"entry": str(f.relative_to(p)), "path": str(target)})
        # 2) 引用的媒体若位于草稿目录内也一并带上（去重）
        for rel in draft_media_paths(draft):
            cand = p / rel
            if not cand.is_file():
                continue
            if any(Path(w["path"]).name.lower() == cand.name.lower() for w in written):
                continue
            target = out / sanitize_filename(cand.name)
            n = 1
            while target.exists():
                target = out / f"{sanitize_filename(cand.stem)}_{n}{cand.suffix}"
                n += 1
            target.write_bytes(cand.read_bytes())
            written.append({"entry": rel, "path": str(target)})
        return written

    payload = p.read_bytes()
    z, names, _meta = open_zip_from_payload(payload)
    for entry in _match_media_entries(draft, names):
        orig = names[entry]
        fname = sanitize_filename(basename(entry), fallback="clip")
        target = out / fname
        n = 1
        while target.exists():
            target = out / f"{Path(fname).stem}_{n}{Path(fname).suffix}"
            n += 1
        target.write_bytes(z.read(orig))
        written.append({"entry": entry, "path": str(target)})
    return written


def extract_jypack(path, out_dir, extract_media: bool = True, extract_xml: bool = True) -> dict:
    """把 jypack 内容解到 out_dir：媒体、xml 条目、report.json。不覆盖既有文件（加 _1 后缀）。"""
    p = Path(path)
    out = Path(out_dir)
    if p.is_dir():
        out.mkdir(parents=True, exist_ok=True)
        written = []
        skip = {".backup", ".agent"}
        for f in sorted(p.rglob("*")):
            if not f.is_file():
                continue
            rel_parts = f.relative_to(p).parts
            if any(part in skip for part in rel_parts):
                continue
            low = f.name.lower()
            is_xml = low.endswith(".xml")
            is_media = f.suffix.lower() in MEDIA_EXTS
            is_doc = low.endswith((".json", ".txt"))
            if not ((extract_xml and is_xml) or is_doc or (extract_media and (is_media or True))):
                continue
            if is_media and not extract_media:
                continue
            target = out.joinpath(*rel_parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                stem, suffix = target.stem, target.suffix
                n = 1
                while target.exists():
                    target = target.with_name(f"{stem}_{n}{suffix}")
                    n += 1
            target.write_bytes(f.read_bytes())
            written.append({"entry": str(f.relative_to(p)), "path": str(target)})
        return {"schema": "otio-bridge.jypack-extract/v1", "source": str(p.resolve()),
                "out_dir": str(out.resolve()), "written": written,
                "container": {"entry_count": len(written), "kind": "draft_folder"}}
    payload = p.read_bytes()
    z, names, meta = open_zip_from_payload(payload)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    written = []
    for norm, orig in sorted(names.items()):
        info = z.getinfo(orig)
        if info.is_dir() or norm.endswith("/"):
            continue
        low = norm.lower()
        is_xml = low.endswith(".xml")
        is_media = low.startswith("media/") or low.startswith("resources/") or low.startswith("assets/")
        if is_xml and not extract_xml:
            continue
        if not (is_xml or low.endswith((".json", ".txt")) or (extract_media and is_media) or extract_media):
            continue
        # 路径处理：占位符前缀去掉；safe_join 会清洗盘符 / 非法字符 / ..，保证不跳出 out_dir
        rel = norm
        m = PLACEHOLDER.match(norm)
        if m:
            rel = m.group(1)
        target = safe_join(out, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            stem, suffix = target.stem, target.suffix
            n = 1
            while target.exists():
                target = target.with_name(f"{stem}_{n}{suffix}")
                n += 1
        target.write_bytes(z.read(orig))
        written.append({"entry": norm, "path": str(target)})
    return {"schema": "otio-bridge.jypack-extract/v1", "source": str(p.resolve()),
            "out_dir": str(out.resolve()), "written": written,
            "container": {"entry_count": len(names), "jy_signature_counts": meta["jy_signature_counts"]}}


def extract_xml_entries(path, out_dir) -> list:
    """只提取 jypack 内已有的 .xml 条目（如官方 canonical XML：target_draft.xml / current_draft.xml）。"""
    p = Path(path)
    payload = p.read_bytes()
    z, names, _meta = open_zip_from_payload(payload)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    res = []
    for norm, orig in sorted(names.items()):
        if not norm.lower().endswith(".xml"):
            continue
        rel = sanitize_filename(basename(norm), fallback="clip")
        target = out / rel
        n = 1
        while target.exists():
            target = out / f"{Path(rel).stem}_{n}{Path(rel).suffix}"
            n += 1
        target.write_bytes(z.read(orig))
        res.append({"entry": norm, "path": str(target)})
    return res
