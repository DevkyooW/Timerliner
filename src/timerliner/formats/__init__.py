"""格式注册表与自动识别。"""
from __future__ import annotations

import zipfile
from pathlib import Path

from .base import Options, FormatHandler
from . import aaf, edl, fcpxml, jianying, otio_json, prproj, resolve, xmeml

HANDLERS = {
    "otio": FormatHandler(
        "otio", "OpenTimelineIO JSON", (".otio",),
        read=otio_json.read, write=otio_json.write,
    ),
    "otioz": FormatHandler(
        "otioz", "OTIOZ 交换包（官方标准 / 剪映优化）", (".otioz",),
        read=otio_json.read, write=otio_json.write,
    ),
    "fcpxml": FormatHandler(
        "fcpxml", "Final Cut Pro X FCPXML (1.7–1.11)", (".fcpxml", ".fcpxmld"),
        read=fcpxml.read, write=fcpxml.write,
    ),
    "xmeml": FormatHandler(
        "xmeml", "FCP7 / Premiere / DaVinci XML (xmeml)", (".xml",),
        read=xmeml.read, write=xmeml.write,
        meta={"aliases": ("xml", "premiere-xml", "davinci-xml", "fcp7xml", "fcp7")},
    ),
    "prproj": FormatHandler(
        "prproj", "Adobe Premiere Pro 工程 (.prproj)", (".prproj",),
        read=prproj.read, write=prproj.write,
        meta={"aliases": ("premiere-proj", "premiereproject")},
    ),
    "drt": FormatHandler(
        "drt", "DaVinci Resolve 时间线归档", (".drt",),
        read=resolve.read, write=resolve.write,
    ),
    "drp": FormatHandler(
        "drp", "DaVinci Resolve 工程归档", (".drp",),
        read=resolve.read, write=resolve.write,
    ),
    "dra": FormatHandler(
        "dra", "DaVinci Resolve 项目存档 (.dra，含 project.drp + 媒体/代理)", (".dra",),
        read=resolve.read, write=resolve.write,
    ),
    "edl": FormatHandler(
        "edl", "CMX3600 EDL（兼容 .edr）", (".edl", ".edr"),
        read=edl.read, write=edl.write,
        meta={"aliases": ("edr",)},
    ),
    "aaf": FormatHandler(
        "aaf", "Avid AAF 基础 Composition", (".aaf",),
        read=aaf.read, write=aaf.write,
    ),
    "jypack": FormatHandler(
        "jypack", "剪映 JYPACK 备份包", (".jypack",),
        read=jianying.read, write=None, can_write=False,
        meta={"aliases": ("jianying",)},
    ),
    "draft": FormatHandler(
        "draft", "剪映工程草稿文件夹 (JianyingPro Drafts) / draft_content.json", (),
        read=jianying.read, write=None, can_write=False,
        meta={"aliases": ("jianying-draft", "jianying_draft", "draft-folder", "jianyingfolder", "draft_folder")},
    ),
}

ALIASES = {
    "otio_json": "otio",
    "otioz": "otioz",
    "fcpxml": "fcpxml",
    "fcpx": "fcpxml",
    "fcp": "fcpxml",
    "xml": "xmeml",
    "xmeml": "xmeml",
    "premiere": "xmeml",
    "premiere-xml": "xmeml",
    "premiere_xml": "xmeml",
    "davinci-xml": "xmeml",
    "davinci_xml": "xmeml",
    "fcp7": "xmeml",
    "fcp7xml": "xmeml",
    "drt": "drt",
    "drp": "drp",
    "dra": "dra",
    "davinci-archive": "dra",
    "edl": "edl",
    "edr": "edl",
    "aaf": "aaf",
    "jypack": "jypack",
    "jianying": "jypack",
    "draft": "draft",
    "jianying-draft": "draft",
    "jianying_draft": "draft",
    "draft-folder": "draft",
    "draft_folder": "draft",
    "jianyingfolder": "draft",
    "prproj": "prproj",
    "premiere-proj": "prproj",
    "premiereproject": "prproj",
    "auto": None,
}


def normalize_format(name: str | None) -> str | None:
    if name is None:
        return None
    key = str(name).strip().lower()
    if key == "auto":
        return None
    if key in HANDLERS:
        return key
    if key in ALIASES:
        return ALIASES[key]
    if key.startswith("."):
        return normalize_format(key[1:])
    raise ValueError(f"不支持的格式: {name}")


def _sniff_xml(path: Path) -> str:
    head = path.read_bytes()[:8192].decode("utf-8", "replace")
    if "<fcpxml" in head:
        return "fcpxml"
    if "<xmeml" in head or "<sequence" in head:
        return "xmeml"
    raise ValueError("无法识别的 XML：既不是 FCPXML 也不是 xmeml")


def _sniff_zip(path: Path) -> str | None:
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
    except Exception:
        return None
    low = [n.lower() for n in names]
    if "content.otio" in low or any(n.endswith("content.otio") for n in low):
        return "otioz"
    if any(n.startswith("seqcontainer/") and n.endswith(".xml") for n in low):
        return "drt"
    if any(n.endswith("draft_content.json") or n.endswith("draft_info.json") for n in low):
        return "jypack"
    return None


def detect_format(path) -> str:
    p = Path(path)
    if p.is_dir():
        if jianying.is_draft_folder(p):
            return "draft"
        if any(x.suffix.lower() == ".jypack" for x in p.glob("*.jypack")):
            return "jypack"
        if resolve._dra_project(p) is not None:
            return "dra"
        # FCPXML bundle 目录（.fcpxmld：里面是 Info.fcpxml）
        if (p / "Info.fcpxml").is_file() or any(p.glob("*.fcpxml")):
            return "fcpxml"
        raise ValueError(f"目录既不是剪映草稿、JYPACK、DRA 项目存档也不是 FCPXML 包: {p.name}")
    suffix = p.suffix.lower()
    if suffix == ".xml":
        return _sniff_xml(p)
    if suffix == ".prproj":
        return "prproj"
    if suffix == ".json":
        head = p.read_bytes()[:512].decode("utf-8", "replace")
        if '"OTIO_SCHEMA"' in head and "Timeline" in head:
            return "otio"
        return "jypack"
    if suffix == ".zip":
        fmt = _sniff_zip(p)
        if fmt in ("otioz", "drt", "jypack"):
            return fmt
        raise ValueError("无法识别该 ZIP 的内部格式")
    if suffix == ".fcpxmld":
        return "fcpxml"
    for name, h in HANDLERS.items():
        if suffix in h.extensions:
            return name
    raise ValueError(f"无法根据扩展名识别格式: {p.name}（请用 --from 指定）")


XML_SOURCE_CHOICES = ("auto", "premiere", "resolve", "fcp7", "fcpx")


def read_timeline(path, fmt: str | None = None, opts: Options | None = None):
    opts = opts or Options()
    xml_source = str(getattr(opts, "xml_source", "auto") or "auto").lower()
    if xml_source not in XML_SOURCE_CHOICES:
        raise ValueError(f"xml_source 只能是 {' / '.join(XML_SOURCE_CHOICES)}")
    if fmt is None:
        try:
            fmt = detect_format(path)
        except ValueError:
            if xml_source in ("premiere", "resolve", "fcp7"):
                fmt = "xmeml"
            elif xml_source == "fcpx":
                fmt = "fcpxml"
            else:
                raise
    f = normalize_format(fmt)
    # 用户显式选择的 XML 来源软件优先于自动识别
    if f == "xmeml" and xml_source == "fcpx":
        f = "fcpxml"
    elif f == "fcpxml" and xml_source in ("premiere", "resolve", "fcp7"):
        f = "xmeml"
    handler = HANDLERS[f]
    if not handler.can_read or handler.read is None:
        raise ValueError(f"格式 {f} 不支持读取")
    timeline = handler.read(path, opts)
    _attach_source_info(timeline, path, f, xml_source)
    return timeline


def _attach_source_info(timeline, path, fmt: str, xml_source: str) -> None:
    """把来源软件判断写入 timeline.metadata.source_app（供 inspect / UI 展示）。"""
    from .detect import LABELS, detect_file

    try:
        det = detect_file(path)
    except Exception:
        det = {}
    app = det.get("app") or "unknown"
    confidence = det.get("confidence") or "low"
    signals = list(det.get("signals") or [])
    if xml_source != "auto" and fmt in ("xmeml", "fcpxml"):
        app = xml_source
        confidence = "user"
        signals.append("用户指定")
    timeline.metadata["source_app"] = {
        "app": app,
        "label": LABELS.get(app, app),
        "confidence": confidence,
        "signals": signals,
        "selected": xml_source,
    }


def write_timeline(timeline, path, fmt: str | None = None, opts: Options | None = None):
    opts = opts or Options()
    if fmt is None:
        suffix = Path(path).suffix.lower()
        fmt = None
        if suffix == ".xml":
            fmt = "xmeml"
        else:
            for name, h in HANDLERS.items():
                if suffix in h.extensions:
                    fmt = name
                    break
        if fmt is None:
            raise ValueError(f"无法根据扩展名判断输出格式: {suffix or '(无后缀)'}，请用 --to 指定")
    f = normalize_format(fmt)
    handler = HANDLERS[f]
    if not handler.can_write or handler.write is None:
        raise ValueError(f"格式 {f} 不支持写入")
    handler.write(timeline, path, opts)
