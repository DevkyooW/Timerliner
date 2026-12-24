"""识别时间线文件由什么软件导出（启发式，带证据与置信度）。

识别结果不只是标注，还用于选择解析优化（见 APP_OPTIMIZATIONS）：
- FCPXML 根元素 `<fcpxml>` → Final Cut Pro X（timeMap 变速）
- xmeml 根元素 `<xmeml>`：按厂商特征字段/文本/版本号推断 Premiere（pproTicks / Time Remap / 链接组）、
  DaVinci Resolve（Speed / 注释）、FCP7（Timeremap）；可对应的效果/变速/转场映射到 OTIO，其余丢弃
- drt / drp → DaVinci Resolve；otioz / jypack → 剪映；aaf → AAF（常见 Avid / Pro Tools）
"""
from __future__ import annotations

import re
from pathlib import Path

LABELS = {
    "premiere": "Adobe Premiere Pro",
    "resolve": "DaVinci Resolve",
    "fcp7": "Final Cut Pro 7",
    "fcpx": "Final Cut Pro X",
    "jianying": "剪映专业版 / CapCut",
    "avid": "Avid Media Composer",
    "generic": "通用",
    "unknown": "未知",
}

# (小写子串, 说明, 分值)
_PREMIERE_MARKERS = (
    ("pproticks", "Premiere 扩展字段 pproTicks", 4),
    ("linkclipref", "Premiere 链接组字段 linkclipref", 3),
    ("adobe premiere", "文本含 Adobe Premiere", 4),
    ("premiere pro", "文本含 Premiere Pro", 4),
)
_RESOLVE_MARKERS = (
    ("davinci resolve", "文本含 DaVinci Resolve", 4),
    ("blackmagic design", "文本含 Blackmagic Design", 4),
    ("resolve", "文本含 Resolve", 1),
)
_FCP7_MARKERS = (
    ("final cut pro", "文本含 Final Cut Pro", 3),
)


def _read_text(path: Path, limit: int = 4_000_000) -> str:
    raw = path.read_bytes()[:limit]
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


# 识别来源软件后会按该软件特性尝试映射的内容（供 UI / API 展示），映射不了的丢弃
APP_OPTIMIZATIONS = {
    "premiere": ["pproTicks 精确源入出点", "Time Remap 变速", "转场", "链接组"],
    "resolve": ["Speed 变速", "转场", "序列注释"],
    "fcp7": ["Timeremap 变速", "转场"],
    "fcpx": ["timeMap 变速"],
}


def _result(app: str, confidence: str, signals: list, candidates: list | None = None, **extra) -> dict:
    out = {
        "app": app,
        "label": LABELS.get(app, app),
        "confidence": confidence,
        "signals": signals,
        "candidates": candidates or [],
    }
    if app in APP_OPTIMIZATIONS:
        out["optimizations"] = list(APP_OPTIMIZATIONS[app])
    out.update(extra)
    return out


def detect_xml_text(text: str) -> dict:
    """从 XML 文本判断来源软件。返回 {app, label, confidence, signals, candidates, xml_kind, version}。"""
    head = text[:20000].lower()
    if "<fcpxml" in head:
        m = re.search(r"<fcpxml[^>]*\bversion=\"([^\"]+)\"", text)
        return _result("fcpx", "high", ["根元素 <fcpxml>"], xml_kind="fcpxml",
                       version=m.group(1) if m else None)

    m = re.search(r"<xmeml[^>]*\bversion=\"([^\"]+)\"", text)
    version = m.group(1) if m else None
    # appspecificdata 里的 appname 是「目标软件声明」（Resolve 导出的 xmeml 也会写 Final Cut Pro），
    # 不能当来源证据，先整段去掉再扫描厂商特征。
    scan_text = re.sub(r"<appspecificdata\b.*?</appspecificdata>", "", text, flags=re.S | re.I)
    lower = scan_text.lower()

    scores = {"premiere": 0, "resolve": 0, "fcp7": 0}
    signals: list[str] = []

    def scan(markers, app):
        seen = set()
        for sub, desc, pts in markers:
            if sub in lower and desc not in seen:
                seen.add(desc)
                # 避免 "resolve" 在 "davinci resolve" 命中后重复计分
                if sub == "resolve" and "davinci resolve" in lower:
                    continue
                scores[app] += pts
                signals.append(desc)

    scan(_PREMIERE_MARKERS, "premiere")
    scan(_RESOLVE_MARKERS, "resolve")
    scan(_FCP7_MARKERS, "fcp7")

    # Resolve 特有写法（FCP7 / Premiere 不会这么写）
    if re.search(r"<clipitem\s+id=\"[^\"]+\s+\d+\"", scan_text):
        scores["resolve"] += 3
        signals.append("clipitem id 为「文件名 序号」（Resolve 风格）")
    for sub, desc, pts in (
        ("graphdict", "变速曲线 graphdict（Resolve Time Remap）", 3),
        ("speedvirtualkf", "变速关键帧 speedvirtualkf（Resolve）", 3),
        ("variablespeed", "变速参数 variablespeed（Resolve）", 2),
        ("(resolve)", "名称含 (Resolve)", 2),
    ):
        if sub in lower:
            scores["resolve"] += pts
            signals.append(desc)

    # 版本号只是弱信号：Premiere 常见 4/5，Resolve 常见 5，FCP7 常见 4
    if version == "5" and scores["resolve"] == 0 and scores["premiere"] == 0:
        scores["resolve"] += 1
        signals.append("xmeml version=\"5\"（Resolve 常见）")
    elif version == "4" and scores["fcp7"] == 0 and scores["premiere"] == 0 and scores["resolve"] == 0:
        scores["fcp7"] += 1
        signals.append("xmeml version=\"4\"（FCP7 常见）")

    candidates = sorted(
        ({"app": a, "label": LABELS[a], "score": s} for a, s in scores.items() if s > 0),
        key=lambda c: -c["score"],
    )
    if not candidates:
        return _result("unknown", "low",
                       ["未见厂商特征字段（xmeml 通用结构）"],
                       candidates=[], xml_kind="xmeml", version=version)

    best = candidates[0]
    if best["score"] >= 4:
        conf = "high"
    elif best["score"] >= 2:
        conf = "medium"
    else:
        conf = "low"
    return _result(best["app"], conf, signals, candidates=candidates,
                   xml_kind="xmeml", version=version)


def detect_file(path) -> dict:
    """对任意受支持文件做格式 + 来源软件识别。"""
    from . import detect_format  # 延迟导入，避免循环依赖

    p = Path(path)
    fmt = detect_format(p)
    info = {"format": fmt, "path": str(p)}
    if fmt == "fcpxml":
        info.update(_result("fcpx", "high", ["FCPXML 文件"], xml_kind="fcpxml"))
    elif fmt == "xmeml":
        info.update(detect_xml_text(_read_text(p)))
    elif fmt in ("drt", "drp", "dra"):
        info.update(_result("resolve", "high", [f"Resolve {fmt.upper()} 归档结构"]))
    elif fmt in ("otioz", "jypack"):
        info.update(_result("jianying", "high", ["剪映 OTIOZ / JYPACK 结构"]))
    elif fmt == "draft":
        info.update(_result("jianying", "high", ["剪映工程草稿文件夹（draft_content.json / Timelines/project.json）"]))
    elif fmt == "prproj":
        info.update(_result("premiere", "high", ["Premiere Pro 工程（PremiereData XML）"]))
    elif fmt == "aaf":
        info.update(_result("avid", "medium", ["AAF 容器（常见于 Avid Media Composer / Pro Tools）"]))
    elif fmt == "edl":
        info.update(_result("generic", "low", ["CMX3600 EDL 为通用文本格式，无厂商信息"]))
    elif fmt in ("drt",):
        info.update(_result("resolve", "high", ["Resolve DRT"]))
    else:
        info.update(_result("unknown", "low", ["OTIO 等通用容器，不含厂商信息"]))
    return info
