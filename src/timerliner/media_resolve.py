"""素材解析 / 重链 / 封包：为 OTIOZ、DRA 等需要打包媒体的输出找回原始素材。

流程：
1. 时间线里每个 Clip 的媒体引用（target_url / name）先看原路径是否存在；
2. 相对路径按 base_dir / 输入文件所在目录 / 输入同级的 MediaFiles 解析；
3. 仍然找不到时，在搜索目录（输入目录 + 用户添加的目录）里按文件名匹配；
4. 文件名对不上时，用 ffprobe 取候选素材的帧数 / 时长 / 帧率 / 编码器 / 分辨率，
   与时间线里片段的使用帧数、帧率、编码器等综合打分，给出「强候选 / 弱候选」；
5. UI 弹出素材链接框让用户确认（弱候选必须手动选择并明确标记），CLI 默认只自动采用
   文件名精确匹配，`--relink-weak` 才对内容匹配的候选自动重链。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from dataclasses import replace
from difflib import SequenceMatcher
from pathlib import Path

import opentimelineio as otio

from .formats.base import Options
from .pathspec import basename, is_absolute_any, local_path, safe_join

VIDEO_EXTS = {
    ".mp4", ".mov", ".mxf", ".mkv", ".avi", ".webm", ".m4v", ".mpg", ".mpeg",
    ".mts", ".m2ts", ".ts", ".flv", ".wmv", ".r3d", ".braw", ".insv", ".dv",
}
AUDIO_EXTS = {".wav", ".aif", ".aiff", ".mp3", ".aac", ".m4a", ".flac", ".ogg", ".wma", ".caf", ".opus"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".exr", ".dpx", ".tga", ".gif", ".heic"}
ALL_MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS | IMAGE_EXTS

MAX_SCAN_FILES = 20000
MAX_CANDIDATES = 5
_PROBE_CACHE: dict[tuple, dict | None] = {}

# ---------------------------------------------------------------------------
# 扫描 / 探测进度（Web UI 搜索文件夹时转圈并显示实时数量）
# ---------------------------------------------------------------------------

_PROGRESS_LOCK = threading.Lock()
_PROGRESS = {"runs": 0, "phase": "", "dir": "", "scanned": 0, "probed": 0, "started": 0.0}


def begin_progress() -> None:
    """开始一次素材计划：没有其它任务在跑时清零计数。"""
    with _PROGRESS_LOCK:
        if _PROGRESS["runs"] == 0:
            _PROGRESS.update({"phase": "", "dir": "", "scanned": 0, "probed": 0, "started": time.time()})
        _PROGRESS["runs"] += 1


def end_progress() -> None:
    with _PROGRESS_LOCK:
        _PROGRESS["runs"] = max(0, _PROGRESS["runs"] - 1)
        if _PROGRESS["runs"] == 0:
            _PROGRESS["phase"] = ""


def progress_snapshot() -> dict:
    with _PROGRESS_LOCK:
        snap = dict(_PROGRESS)
    snap["active"] = snap.pop("runs") > 0
    snap["elapsed"] = round(time.time() - snap["started"], 2) if snap["started"] else 0.0
    return snap


def _progress_set(**kw) -> None:
    """只在有素材计划在跑时记录（单独的探测 / 缩略图请求不污染计数）。"""
    with _PROGRESS_LOCK:
        if _PROGRESS["runs"] > 0:
            _PROGRESS.update(kw)


def _progress_bump(field: str, step: int = 1) -> None:
    with _PROGRESS_LOCK:
        if _PROGRESS["runs"] > 0:
            _PROGRESS[field] = int(_PROGRESS.get(field) or 0) + step


# ---------------------------------------------------------------------------
# 媒体探测（ffprobe，缺失时优雅降级）
# ---------------------------------------------------------------------------

def _ffprobe() -> str | None:
    return shutil.which("ffprobe") or shutil.which("ffprobe.exe")


def _parse_fraction(v: str) -> float | None:
    try:
        if "/" in str(v):
            a, b = str(v).split("/", 1)
            return float(a) / float(b) if float(b) else None
        return float(v)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def probe_media(path) -> dict | None:
    """返回 {frames, fps, duration, codec, width, height, has_video, has_audio, timecode}。"""
    p = Path(path)
    try:
        st = p.stat()
        key = (str(p).lower(), st.st_size, st.st_mtime_ns)
    except OSError:
        return None
    if key in _PROBE_CACHE:
        return _PROBE_CACHE[key]
    exe = _ffprobe()
    if not exe:
        _PROBE_CACHE[key] = None
        return None
    _progress_set(phase="probe")
    _progress_bump("probed")
    cmd = [exe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(p)]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=20)
        data = json.loads((r.stdout or b"{}").decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        _PROBE_CACHE[key] = None
        return None
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    info = {
        "has_video": v is not None,
        "has_audio": a is not None,
        "codec": (v or a or {}).get("codec_name") or "",
        "width": int((v or {}).get("width") or 0),
        "height": int((v or {}).get("height") or 0),
        "fps": _parse_fraction((v or {}).get("r_frame_rate") or (v or {}).get("avg_frame_rate") or ""),
        "frames": None,
        "duration": None,
        "timecode": (fmt.get("tags") or {}).get("timecode") or "",
        "pix_fmt": (v or {}).get("pix_fmt") or "",
        "sample_rate": None,
        "channels": None,
        "bitrate": None,
    }
    try:
        if a is not None and a.get("sample_rate"):
            info["sample_rate"] = int(a["sample_rate"])
    except (TypeError, ValueError):
        pass
    try:
        if a is not None and a.get("channels"):
            info["channels"] = int(a["channels"])
    except (TypeError, ValueError):
        pass
    try:
        if fmt.get("bit_rate"):
            info["bitrate"] = int(fmt["bit_rate"])
    except (TypeError, ValueError):
        pass
    try:
        if fmt.get("duration"):
            info["duration"] = float(fmt["duration"])
    except (TypeError, ValueError):
        pass
    nb = (v or {}).get("nb_frames")
    try:
        if nb and int(nb) > 0:
            info["frames"] = int(nb)
    except (TypeError, ValueError):
        pass
    if info["frames"] is None and info.get("duration") and info.get("fps"):
        info["frames"] = int(round(info["duration"] * info["fps"]))
    if info["duration"] is None and info.get("frames") and info.get("fps"):
        info["duration"] = info["frames"] / info["fps"]
    _PROBE_CACHE[key] = info
    return info


# ---------------------------------------------------------------------------
# 时间线里的媒体收集
# ---------------------------------------------------------------------------

def _fps_value(rate) -> float:
    try:
        r = float(rate)
        return r if 0 < r < 1000 else 0.0
    except (TypeError, ValueError):
        return 0.0


def media_key(clip) -> str:
    """媒体条目的稳定标识：优先原始 target_url，其次名称。"""
    from .otio_utils import clip_url

    url = (clip_url(clip) or "").strip()
    if url:
        return url
    return (clip.name or "").strip()


def _media_kind(clip, track_kind="") -> str:
    md = clip.metadata.get("otio_bridge") or {}
    try:
        kind = str(md.get("media_kind") or "").lower()
    except Exception:  # noqa: BLE001
        kind = ""
    if kind in ("video", "audio", "image", "text"):
        return kind
    if str(track_kind).lower().startswith("a"):
        return "audio"
    url = (media_key(clip) or "").lower()
    ext = os.path.splitext(url)[1]
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in IMAGE_EXTS:
        return "image"
    return "video"


def _expected_hints(clip) -> dict:
    hints: dict = {}

    def walk(obj, depth=0):
        if depth > 4 or obj is None:
            return
        try:
            pairs = list(obj.items())
        except Exception:  # noqa: BLE001
            return
        for k, v in pairs:
            kl = str(k).lower()
            if isinstance(v, (dict,)) or (hasattr(v, "items") and hasattr(v, "keys")):
                walk(v, depth + 1)
                continue
            if kl in ("codec", "video_codec", "video_codec_name") and v and "codec" not in hints:
                hints["codec"] = str(v).lower()
            elif kl in ("width", "source_width") and v and "width" not in hints:
                try:
                    hints["width"] = int(v)
                except (TypeError, ValueError):
                    pass
            elif kl in ("height", "source_height") and v and "height" not in hints:
                try:
                    hints["height"] = int(v)
                except (TypeError, ValueError):
                    pass
            elif kl in ("fps", "source_fps") and v and "fps" not in hints:
                f = _fps_value(v)
                if f:
                    hints["fps"] = f
            elif kl in ("file_duration", "asset_duration") and v and "file_frames" not in hints:
                try:
                    hints["file_frames"] = int(v)
                except (TypeError, ValueError):
                    pass
    try:
        walk(clip.metadata)
    except Exception:  # noqa: BLE001
        pass
    return hints


def collect_media(timeline) -> list[dict]:
    """按 media_key 汇总时间线里引用到的媒体（只统计有引用的 Clip）。"""
    from .otio_utils import clip_url, item_duration_at

    out: dict[str, dict] = {}
    order: list[str] = []
    for track in timeline.tracks:
        tkind = str(getattr(track, "kind", "") or "")
        for item in track:
            if not isinstance(item, otio.schema.Clip):
                continue
            url = (clip_url(item) or "").strip()
            name = (item.name or "").strip()
            if not url and not name:
                continue  # 文字 / 占位
            key = url or name
            entry = out.get(key)
            sr = getattr(item, "source_range", None)
            frames = 0
            start = 0
            fps = 0.0
            if sr is not None:
                try:
                    fps = _fps_value(sr.duration.rate) or _fps_value(sr.start_time.rate)
                    start = int(round(float(sr.start_time.value)))
                    frames = int(round(float(sr.duration.value)))
                except Exception:  # noqa: BLE001
                    pass
            needed = start + frames
            hints = _expected_hints(item)
            kind = _media_kind(item, tkind)
            if entry is None:
                entry = {
                    "key": key, "name": name or basename(url),
                    "url": url, "kind": kind, "clips": 0,
                    "expected": {"frames": needed, "start": start, "duration": frames,
                                 "file_frames": hints.get("file_frames"),
                                 "fps": round(fps, 4) if fps else None,
                                 "seconds": round(needed / fps, 3) if fps else None,
                                 "codec": hints.get("codec", ""),
                                 "width": hints.get("width"), "height": hints.get("height")},
                }
                out[key] = entry
                order.append(key)
            entry["clips"] += 1
            exp = entry["expected"]
            if needed > exp["frames"]:
                exp["frames"] = needed
                exp["seconds"] = round(needed / fps, 3) if fps else None
            if fps and not exp["fps"]:
                exp["fps"] = round(fps, 4)
            for k in ("codec", "width", "height", "file_frames"):
                if hints.get(k) and exp.get(k) in (None, ""):
                    exp[k] = hints[k]
    return [out[k] for k in order]


# ---------------------------------------------------------------------------
# 路径解析与候选评分
# ---------------------------------------------------------------------------

def _candidate_bases(input_path: Path, opts: Options, relink_dirs=None) -> list[Path]:
    bases: list[Path] = []
    if opts.base_dir:
        bases.append(Path(opts.base_dir))
    if input_path.is_dir():
        bases.append(input_path)
        mf = input_path / "MediaFiles"
        if mf.is_dir():
            bases.append(mf)
    else:
        bases.append(input_path.parent)
    for d in relink_dirs or []:
        if d:
            bases.append(Path(d))
    uniq: list[Path] = []
    seen = set()
    for b in bases:
        try:
            key = str(b.resolve()).lower()
        except OSError:
            key = str(b).lower()
        if key not in seen:
            seen.add(key)
            uniq.append(b)
    return uniq


def _local_from_url(url: str) -> Path | None:
    """把媒体引用换算成本机 Path。

    统一走 ``pathspec.local_path``：file URL（含 ``file://localhost/D:/x`` 盘符与 UNC）、
    Windows 反斜杠相对路径、POSIX 绝对路径在 Windows / macOS 上得到一致结果。
    """
    return local_path(url)


def resolve_direct(url: str, bases: list[Path]) -> Path | None:
    """原路径 / 相对路径直接解析。"""
    p = _local_from_url(url)
    if p is None:
        return None
    if is_absolute_any(str(p)):
        # 原产平台意义上的绝对路径（盘符 / UNC / POSIX 绝对）：不与搜索目录拼接
        return p if p.is_file() else None
    for b in bases:
        try:
            cand = (b / p)
            if cand.is_file():
                return cand
        except OSError:
            continue
    return None


def scan_media(dirs: list[Path]) -> list[Path]:
    out: list[Path] = []
    seen: set[str] = set()
    for d in dirs:
        try:
            if not d.is_dir():
                continue
        except OSError:
            continue
        _progress_set(phase="scan", dir=str(d))
        for root, subdirs, files in os.walk(d):
            subdirs[:] = [s for s in subdirs if not s.startswith(".") and s.lower() not in (
                "__pycache__", "node_modules", "$recycle.bin", "system volume information")]
            for f in files:
                ext = os.path.splitext(f)[1].lower()
                if ext not in ALL_MEDIA_EXTS:
                    continue
                full = os.path.join(root, f)
                k = full.lower()
                if k in seen:
                    continue
                seen.add(k)
                out.append(Path(full))
                _progress_bump("scanned")
                if len(out) >= MAX_SCAN_FILES:
                    return out
    return out


def _norm_stem(path_or_name: str) -> str:
    stem = os.path.splitext(basename(path_or_name))[0]
    return "".join(ch for ch in stem.lower() if ch.isalnum())


def _candidate_entry(path: Path, expected: dict) -> dict:
    info = probe_media(path) or {}
    try:
        st = path.stat()
        size, mtime = st.st_size, int(st.st_mtime)
    except OSError:
        size, mtime = None, None
    return {
        "path": str(path), "name": path.name,
        "frames": info.get("frames"), "fps": info.get("fps"),
        "duration": round(info["duration"], 3) if info.get("duration") else None,
        "codec": info.get("codec") or "", "width": info.get("width") or None,
        "height": info.get("height") or None, "timecode": info.get("timecode") or "",
        "pix_fmt": info.get("pix_fmt") or "",
        "sample_rate": info.get("sample_rate"), "channels": info.get("channels"),
        "bitrate": info.get("bitrate"),
        "has_video": bool(info.get("has_video")), "has_audio": bool(info.get("has_audio")),
        "size": size, "mtime": mtime,
    }


def describe_media(path) -> dict:
    """单个素材文件的属性（Web UI 的 /api/media/probe 用；手动选择的文件也走这里）。"""
    p = Path(path)
    if not p.is_file():
        raise ValueError(f"文件不存在: {p}")
    return _candidate_entry(p, {})


def score_candidate(cand: dict, expected: dict, kind: str) -> tuple[int, list[str], bool] | None:
    """返回 (score, reasons, strong)；候选时长不足片段需要时返回 None。"""
    reasons: list[str] = []
    score = 0
    name_key = expected.get("name") or expected.get("url") or ""
    cand_name = cand.get("name") or ""
    if cand_name.lower() == basename(expected.get("url") or expected.get("name") or "").lower():
        score += 40
        reasons.append("文件名一致")
    else:
        ratio = SequenceMatcher(None, _norm_stem(name_key), _norm_stem(cand_name)).ratio()
        if ratio >= 0.8:
            score += 22
            reasons.append("文件名高度相似 (%d%%)" % round(ratio * 100))
        elif ratio >= 0.45:
            score += 10
            reasons.append("文件名部分相似 (%d%%)" % round(ratio * 100))

    exp_frames = int(expected.get("frames") or 0)
    exp_file_frames = int(expected.get("file_frames") or 0)
    exp_fps = float(expected.get("fps") or 0)
    cand_frames = int(cand.get("frames") or 0)
    cand_fps = float(cand.get("fps") or 0)
    frames_exact = False
    if exp_file_frames and cand_frames:
        # 工程里记录了素材完整时长：直接比总帧数（最可靠）
        if cand_frames + 2 < exp_frames:
            return None
        diff = abs(cand_frames - exp_file_frames)
        if diff <= 1:
            score += 30
            frames_exact = True
            reasons.append("总帧数吻合 (%d 帧)" % cand_frames)
        elif diff <= max(2, round(exp_file_frames * 0.01)):
            score += 14
            reasons.append("总时长接近（差 %d 帧）" % diff)
        elif cand_frames >= exp_file_frames:
            score += 5
            reasons.append("时长可容纳素材")
    elif exp_frames and cand_frames:
        if cand_frames + 2 < exp_frames:
            return None  # 候选比片段需要的时长短，不可能
        diff = cand_frames - exp_frames
        if diff <= 2:
            score += 25
            frames_exact = True
            reasons.append("帧数吻合 (%d 帧)" % cand_frames)
        elif exp_fps and diff <= round(exp_fps):
            score += 14
            reasons.append("时长接近（多 %d 帧）" % diff)
        elif exp_fps and diff <= round(exp_fps * 10):
            score += 5
            reasons.append("时长可容纳片段")
    if exp_fps and cand_fps and abs(exp_fps - cand_fps) <= 0.02:
        score += 10
        reasons.append("帧率一致 (%s)" % ("%g" % cand_fps))
    exp_codec = (expected.get("codec") or "").lower()
    if exp_codec and cand.get("codec") and exp_codec == cand["codec"].lower():
        score += 15
        reasons.append("编码一致 (%s)" % cand["codec"])
    exp_w, exp_h = expected.get("width"), expected.get("height")
    if exp_w and exp_h and cand.get("width") == exp_w and cand.get("height") == exp_h:
        score += 8
        reasons.append("分辨率一致 (%dx%d)" % (exp_w, exp_h))
    if kind in ("video", "audio", "image"):
        if (kind == "video" and cand.get("width")) or (kind == "audio" and not cand.get("width")) \
                or (kind == "image" and cand.get("width")):
            score += 5
    strong = (frames_exact and (not exp_fps or (cand_fps and abs(exp_fps - cand_fps) <= 0.02))) \
        or score >= 55
    return score, reasons, strong


def _match_by_name(name: str, files: list[Path]) -> list[Path]:
    want = basename(name).lower()
    if not want:
        return []
    return [f for f in files if f.name.lower() == want]


_PACKAGE_CACHE: dict[tuple, Path] = {}


def package_media_resolver(input_path):
    """输入是含媒体的包（.otioz / .zip）时，返回「相对路径 → 包内素材本地路径」的解析函数。

    包内媒体按需解到临时目录（进程退出时清理），这样封包到另一个 OTIOZ / DRA、写文件路径类
    格式时都能拿到真实文件；包内没有对应条目时返回 None，交给后续的路径 / 文件名解析。
    """
    import atexit
    import tempfile
    import zipfile
    from urllib.parse import unquote

    p = Path(input_path)
    if not p.is_file():
        return None
    try:
        if not zipfile.is_zipfile(p):
            return None
    except OSError:
        return None
    try:
        with zipfile.ZipFile(p) as z:
            names = [n for n in z.namelist() if not n.endswith("/")]
    except Exception:  # noqa: BLE001
        return None
    if not names:
        return None
    lower_map = {n.replace("\\", "/").lower(): n for n in names}
    base_map: dict[str, str] = {}
    for n in names:
        base_map.setdefault(n.replace("\\", "/").rsplit("/", 1)[-1].lower(), n)
    state = {"root": None}

    def _tmp_root() -> Path:
        if state["root"] is None:
            root = Path(tempfile.mkdtemp(prefix="timerliner-pkg-"))
            atexit.register(shutil.rmtree, str(root), True)
            state["root"] = root
        return state["root"]

    def resolve(url):
        u = unquote(str(url or "").strip()).replace("\\", "/")
        while u.startswith("./"):
            u = u[2:]
        if not u or "://" in u or is_absolute_any(u):
            return None
        member = lower_map.get(u.lower())
        if member is None:
            member = base_map.get(u.rsplit("/", 1)[-1].lower())
        if member is None:
            return None
        key = (str(p).lower(), member)
        cached = _PACKAGE_CACHE.get(key)
        if cached is not None and cached.is_file():
            return cached
        dst = safe_join(_tmp_root(), member)
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            with zipfile.ZipFile(p) as z, z.open(member) as src, open(dst, "wb") as out:
                shutil.copyfileobj(src, out)
        except Exception:  # noqa: BLE001
            return None
        _PACKAGE_CACHE[key] = dst
        return dst

    return resolve


def plan_media_for_timeline(timeline, input_path, opts: Options | None = None,
                            relink_dirs=None) -> dict:
    opts = opts or Options()
    inp = Path(input_path)
    bases = _candidate_bases(inp, opts, relink_dirs)
    search_dirs = [b for b in bases if b.is_dir()]
    files: list[Path] | None = None
    items: list[dict] = []
    entries = collect_media(timeline)
    package = package_media_resolver(inp)

    def get_files():
        nonlocal files
        if files is None:
            files = scan_media(search_dirs)
        return files

    for entry in entries:
        url = entry.get("url") or ""
        out = dict(entry)
        out.update({"status": "missing", "resolved": False, "path": None, "candidates": [],
                    "confidence": "", "suggested": None, "reason": ""})
        packed = package(url) if (package and url) else None
        if packed is not None:
            out.update({"status": "ok", "resolved": True, "path": str(packed),
                        "confidence": "package", "reason": "输入包内素材（已解到临时目录）"})
            items.append(out)
            continue
        direct = resolve_direct(url, bases) if url else None
        if direct is not None:
            out.update({"status": "ok", "resolved": True, "path": str(direct),
                        "confidence": "exact", "reason": "原路径存在"})
            items.append(out)
            continue
        # 文件名精确匹配（输入目录 / 搜索目录里找）
        named = _match_by_name(url or entry.get("name"), get_files())
        # 优先当前工程目录
        if not named:
            named = _match_by_name(entry.get("name"), get_files())
        if named:
            out.update({"status": "name", "resolved": True, "path": str(named[0]),
                        "confidence": "name", "reason": "文件名一致（重链）",
                        "candidates": [{"path": str(p), "name": p.name, "score": 100,
                                        "confidence": "name", "reasons": ["文件名一致"]}
                                       for p in named[:MAX_CANDIDATES]]})
            items.append(out)
            continue
        # 内容匹配：时长/帧数/帧率/编码器/文件名相似
        expected = entry["expected"]
        scored = []
        for f in get_files():
            c = _candidate_entry(f, expected)
            r = score_candidate(c, expected, entry.get("kind", ""))
            if r is None:
                continue
            score, reasons, strong = r
            if score <= 0:
                continue
            scored.append({**c, "score": score, "confidence": "strong" if strong else "weak",
                           "reasons": reasons})
        scored.sort(key=lambda c: (-c["score"], c["name"].lower()))
        top = scored[:MAX_CANDIDATES]
        out["candidates"] = top
        if top:
            best = top[0]
            out["suggested"] = best["path"]
            out["confidence"] = best["confidence"]
            out["status"] = "strong" if best["confidence"] == "strong" else "weak"
            out["reason"] = "；".join(best["reasons"])
        else:
            out["reason"] = "未找到候选素材"
        items.append(out)

    resolved = sum(1 for it in items if it["resolved"])
    return {
        "total": len(items), "resolved": resolved, "missing": len(items) - resolved,
        "has_media": bool(items), "items": items,
        "search_dirs": [str(d) for d in search_dirs],
        "scanned": len(files) if files is not None else 0,
    }


def plan_for_input(input_path, fmt: str | None = None, timeline_indices=None,
                   opts: Options | None = None, relink_dirs=None) -> dict:
    """对输入文件（可多时间线）做素材计划；同一条素材在多个时间线里只出现一次。"""
    from .formats import read_timeline

    inp = Path(input_path)
    opts = opts or Options()
    idxs = list(timeline_indices or [0])
    merged: dict[str, dict] = {}
    search_dirs: list[str] = []
    scanned = 0
    begin_progress()
    try:
        for idx in idxs:
            o = replace(opts)
            o.timeline_index = idx
            tl = read_timeline(inp, fmt, o)
            plan = plan_media_for_timeline(tl, inp, o, relink_dirs)
            if not search_dirs:
                search_dirs = plan["search_dirs"]
            scanned = max(scanned, int(plan.get("scanned") or 0))
            for item in plan["items"]:
                k = item["key"]
                if k in merged:
                    merged[k]["clips"] += item["clips"]
                    continue
                merged[k] = item
    finally:
        end_progress()
    items = list(merged.values())
    resolved = sum(1 for it in items if it["resolved"])
    return {
        "ok": True, "input": str(inp), "total": len(items), "resolved": resolved,
        "missing": len(items) - resolved, "has_media": bool(items),
        "items": items, "search_dirs": search_dirs, "scanned": scanned,
    }


# ---------------------------------------------------------------------------
# 把选择写回时间线
# ---------------------------------------------------------------------------

def _clip_refs(clip) -> list:
    refs = []
    try:
        mr = clip.media_references
        if mr:
            refs = list(mr.values())
    except Exception:  # noqa: BLE001
        refs = []
    if not refs:
        try:
            if clip.media_reference is not None:
                refs = [clip.media_reference]
        except Exception:  # noqa: BLE001
            refs = []
    return refs


def _set_clip_url(clip, new_url: str):
    for ref in _clip_refs(clip):
        try:
            old = getattr(ref, "target_url", "") or ""
            if old:
                ref.target_url = new_url
        except Exception:  # noqa: BLE001
            continue


def apply_media_map(timeline, mapping: dict | None) -> int:
    """按 {media_key: 本地素材路径} 把 Clip 的媒体引用改到指定路径。返回改动数。"""
    if not mapping:
        return 0
    norm = {str(k).strip(): str(v) for k, v in mapping.items() if k and v}
    changed = 0
    for clip in timeline.find_children(otio.schema.Clip):
        key = media_key(clip)
        target = norm.get(key)
        if not target or not Path(target).is_file():
            continue
        _set_clip_url(clip, target)
        try:
            clip.metadata["otio_bridge"]["relinked_to"] = target
        except Exception:  # noqa: BLE001
            pass
        changed += 1
    return changed


def relink_timeline(timeline, input_path, opts: Options | None = None, rewrite: bool = True) -> dict:
    """CLI / 后台自动重链：先应用 media_map，再按文件名自动重链，--relink-weak 时采用强/弱候选。

    ``rewrite=False`` 时只做解析与报告，不改时间线里的 target_url（写不封包的 OTIOZ 时保持
    包内相对路径 / 原绝对路径）。
    """
    opts = opts or Options()
    applied = apply_media_map(timeline, opts.media_map)
    plan = plan_media_for_timeline(timeline, input_path, opts, opts.relink_dirs)
    mapping: dict[str, str] = {}
    for item in plan["items"]:
        if item["resolved"]:
            # 文件名匹配（status=name）要把 target_url 改到新位置；
            # file:// URL 形式的原路径也统一改成解析后的本地路径（后续封包/重链都要用）
            p = item.get("path")
            if p and os.path.normcase(str(p)) != os.path.normcase(str(item["key"])):
                mapping[item["key"]] = p
            continue
        if opts.relink_weak and item.get("suggested") and item["status"] in ("strong", "weak"):
            mapping[item["key"]] = item["suggested"]
    auto = apply_media_map(timeline, mapping) if (mapping and rewrite) else 0
    unresolved = [
        {"key": it["key"], "name": it.get("name"), "reason": it.get("reason"), "status": it.get("status")}
        for it in plan["items"] if not it["resolved"]
    ]
    return {"applied_map": applied, "auto_relinked": auto,
            "total": plan["total"], "missing": len(unresolved), "unresolved": unresolved[:30],
            "items": [{k: it.get(k) for k in ("key", "name", "status", "path", "reason")}
                      for it in plan["items"]]}
