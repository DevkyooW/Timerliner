"""otio-bridge 命令行入口。"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from dataclasses import replace
from pathlib import Path

from . import __version__
from .formats import ALIASES, HANDLERS, XML_SOURCE_CHOICES, detect_format, normalize_format, read_timeline, write_timeline
from .formats.base import Options
from .formats.detect import detect_file
from .formats import jianying
from .otio_utils import timeline_rate, clip_url
from .pathspec import local_path, sanitize_filename

import opentimelineio as otio


def _summary(timeline, fmt="") -> dict:
    rate = timeline_rate(timeline)
    tracks = []
    total = 0
    for t in timeline.tracks:
        cur = 0
        clips = []
        for item in t:
            if isinstance(item, otio.schema.Transition):
                continue
            dur = int(round(item.duration().value)) if item.source_range else 0
            if isinstance(item, otio.schema.Clip):
                entry = {
                    "name": item.name,
                    "start_frame": cur,
                    "duration_frame": dur,
                    "source_start_frame": int(round(item.source_range.start_time.value)) if item.source_range else 0,
                    "url": (item.media_reference.target_url if hasattr(item.media_reference, "target_url") else "") or "",
                }
                effs = []
                for eff in getattr(item, "effects", None) or []:
                    if isinstance(eff, otio.schema.FreezeFrame):
                        effs.append({"type": "FreezeFrame", "speed": 0})
                    elif isinstance(eff, otio.schema.LinearTimeWarp):
                        effs.append({"type": "LinearTimeWarp", "speed": float(eff.time_scalar)})
                if effs:
                    entry["effects"] = effs
                clips.append(entry)
            cur += dur
        total = max(total, cur)
        tracks.append({
            "name": t.name,
            "kind": "audio" if t.kind == otio.schema.TrackKind.Audio else "video",
            "items": len(list(t)),
            "transitions": sum(1 for it in t if isinstance(it, otio.schema.Transition)),
            "clips": clips,
        })
    out = {
        "format": fmt,
        "name": timeline.name,
        "rate": float(rate),
        "duration_frames": total,
        "duration_seconds": round(total / float(rate), 3) if float(rate) else 0,
        "track_count": len(tracks),
        "tracks": tracks,
    }
    sa = timeline.metadata.get("source_app")
    if sa:
        out["source_app"] = _plain(sa)
    ob = timeline.metadata.get("otio_bridge") or {}
    for key in ("xmeml_import", "fcpxml_import"):
        if hasattr(ob, "get") and ob.get(key):
            out[key] = _plain(ob[key])
    return out


def _build_options(args) -> Options:
    opts = Options()
    if getattr(args, "fps", None):
        opts.fps = args.fps
    if getattr(args, "timeline_index", None) is not None:
        opts.timeline_index = args.timeline_index
    if getattr(args, "fcpxml_version", None):
        opts.fcpxml_version = args.fcpxml_version
    if getattr(args, "template_drp", None):
        opts.template = args.template_drp
    if getattr(args, "copy_media", False):
        opts.copy_media = True
    if getattr(args, "base_dir", None):
        opts.base_dir = args.base_dir
    if getattr(args, "drop_frame", False):
        opts.drop_frame = True
    if getattr(args, "no_drop_frame", False):
        opts.drop_frame = False
    if getattr(args, "xml_source", None):
        opts.xml_source = args.xml_source
    jt = getattr(args, "jypack_timeline", None)
    if jt is None:
        jt = getattr(args, "timeline", None)
    if jt is not None:
        try:
            opts.jypack_timeline = int(jt)
        except (TypeError, ValueError):
            opts.jypack_timeline = 0
    if getattr(args, "extract_media", False):
        opts.jypack_extract_media = True
    relink_dirs = getattr(args, "relink_dir", None) or []
    if relink_dirs:
        opts.relink_dirs = [str(d) for d in relink_dirs]
    mm = getattr(args, "media_map", None)
    if mm:
        text = str(mm).strip()
        try:
            if text.startswith("{"):
                opts.media_map = json.loads(text)
            else:
                opts.media_map = json.loads(Path(text).read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"--media-map 不是合法 JSON: {exc}")
    if getattr(args, "relink_weak", False):
        opts.relink_weak = True
    if getattr(args, "no_jianying", False):
        opts.jianying = False
    if getattr(args, "approx", False):
        opts.approx = True
    return opts


def _selection(args, default="0"):
    """读取时间线选择：--timelines 优先，其次 --jypack-timeline / --timeline，最后 --timeline-index。"""
    for attr in ("timelines", "jypack_timeline", "timeline"):
        val = getattr(args, attr, None)
        if val not in (None, ""):
            return str(val)
    ti = getattr(args, "timeline_index", None)
    if ti is not None:
        return str(ti)
    return default


def _safe_name(name: str) -> str:
    """时间线名 → 可用作文件名/目录名的安全名字（双端合法：去非法字符、保留名、超长裁剪）。"""
    return sanitize_filename(name, fallback="Timeline")


def _convert_jypack(src, dst, to_fmt, opts, timeline_sel="0", extract_media=False):
    """把 jypack / 剪映草稿的一条或多条时间线写成目标格式；extract_media 时把所选时间线素材解到 <timelineName>_clips。"""
    timelines = jianying.list_timelines(src)
    if not timelines:
        raise ValueError("jypack 中没有可用的时间线")
    sel = str(timeline_sel if timeline_sel is not None else "0").strip().lower()
    if sel in ("all", "*"):
        indices = [t["index"] for t in timelines]
    else:
        idxs = []
        for part in sel.replace(";", ",").split(","):
            part = part.strip()
            if not part:
                continue
            try:
                idxs.append(int(part))
            except ValueError:
                raise ValueError(f"时间线选项只能是 all 或数字序号（共 {len(timelines)} 条）")
        for i in idxs:
            if i < 0 or i >= len(timelines):
                raise ValueError(f"jypack 中共有 {len(timelines)} 条时间线，序号 {i} 超出范围（从 0 开始）")
        indices = sorted(dict.fromkeys(idxs or [0]))

    results = []
    used_paths = set()
    dst_p = Path(dst)
    for idx in indices:
        draft, _info = jianying.load_draft(src, idx)
        tl = jianying.draft_to_timeline(draft, opts)
        tl_name = _safe_name(tl.name or f"Timeline_{idx + 1}")
        if len(indices) == 1:
            out_path = dst_p
        else:
            out_path = dst_p.with_name(f"{dst_p.stem}_{tl_name}{dst_p.suffix}")
            n = 1
            while str(out_path).lower() in used_paths or out_path.exists():
                out_path = dst_p.with_name(f"{dst_p.stem}_{tl_name}_{n}{dst_p.suffix}")
                n += 1
        used_paths.add(str(out_path).lower())
        write_timeline(tl, out_path, to_fmt, opts)
        clips_dir = None
        media_written = []
        if extract_media:
            clips_dir = out_path.parent / f"{tl_name}_clips"
            media_written = jianying.extract_media_for_draft(src, draft, clips_dir, idx)
        results.append({
            "index": idx, "timeline": tl, "output": str(out_path),
            "clips_dir": str(clips_dir) if clips_dir else None,
            "media_written": media_written,
        })
    return results


def _extract_dra_media(tl, parent_dir: Path, tl_name: str):
    """把 DRA 所选时间线引用到的媒体复制到 <时间线名>_clips/。"""
    clips_dir = parent_dir / f"{tl_name}_clips"
    written = []
    seen = set()
    for clip in tl.find_children(otio.schema.Clip):
        u = clip_url(clip)
        if not u:
            continue
        src = local_path(u)  # file URL / 盘符 / UNC 统一换算，双端一致
        if src is None or not src.is_file():
            continue
        fname = sanitize_filename(src.name)
        if fname.lower() in seen:
            continue
        seen.add(fname.lower())
        clips_dir.mkdir(parents=True, exist_ok=True)
        dst = clips_dir / fname
        if not dst.exists():
            shutil.copy2(src, dst)
        written.append(str(dst))
    return clips_dir, written


def _convert_multi(src, dst, to_fmt, opts, selection, extract_media=False):
    """通用多时间线转换（xmeml / fcpxml / prproj / drt / drp / aaf / jypack / 剪映草稿）。"""
    try:
        src_fmt = detect_format(src)
    except ValueError:
        src_fmt = None
    if src_fmt in ("jypack", "draft"):
        return _convert_jypack(src, dst, to_fmt, opts, selection, extract_media)
    from .formats.timelines import list_timelines, parse_selection

    timelines = list_timelines(src, src_fmt)
    indices = parse_selection(selection, len(timelines))
    results = []
    used = set()
    dst_p = Path(dst)
    # 目标为 OTIOZ 且指定了 fps：fps 是「输出时间线帧率」。对本身带帧率的输入（按帧号存储）读取时
    # 不覆盖源帧率，只读完后按目标帧率重算帧数（保持秒数）；EDL 等无帧率来源才用 fps 读。
    read_base = opts
    write_opts = opts
    if to_fmt == "otioz" and opts.fps:
        write_opts = replace(opts, out_fps=opts.fps)
        if src_fmt in ("xmeml", "prproj", "drt", "drp", "dra", "aaf"):
            read_base = replace(opts, fps=None)
    for idx in indices:
        o2 = replace(read_base)
        o2.timeline_index = idx
        tl = read_timeline(src, None, o2)
        media_report = None
        if to_fmt in ("otioz", "dra") or o2.media_map or o2.relink_dirs or o2.relink_weak:
            from .media_resolve import relink_timeline
            # 写不封包的 OTIOZ 时不改写 target_url（保持包内相对路径 / 原绝对路径）
            rewrite = not (to_fmt == "otioz" and not o2.copy_media)
            media_report = relink_timeline(tl, src, o2, rewrite=rewrite)
        tl_name = _safe_name(tl.name or timelines[idx].get("name") or f"Timeline_{idx + 1}")
        if len(indices) == 1:
            out_path = dst_p
        else:
            out_path = dst_p.with_name(f"{dst_p.stem}_{tl_name}{dst_p.suffix}")
            n = 1
            while str(out_path).lower() in used or out_path.exists():
                out_path = dst_p.with_name(f"{dst_p.stem}_{tl_name}_{n}{dst_p.suffix}")
                n += 1
        used.add(str(out_path).lower())
        write_timeline(tl, out_path, to_fmt, replace(write_opts, timeline_index=idx))
        clips_dir = None
        media_written = []
        if extract_media and src_fmt == "dra":
            clips_dir, media_written = _extract_dra_media(tl, out_path.parent, tl_name)
        results.append({
            "index": idx, "timeline": tl, "output": str(out_path),
            "clips_dir": str(clips_dir) if clips_dir else None,
            "media_written": media_written,
            "media_relink": media_report,
            "meta": timelines[idx],
        })
    return results


def cmd_formats(args):
    for name, h in HANDLERS.items():
        flags = []
        if h.can_read:
            flags.append("读")
        if h.can_write:
            flags.append("写")
        exts = " ".join(h.extensions)
        print(f"{name:8s} {h.label:42s} [{','.join(flags)}] {exts}")
    aliases = {k: v for k, v in ALIASES.items() if v and k != v}
    print("\n别名:", ", ".join(f"{k}->{v}" for k, v in sorted(aliases.items())))


def cmd_convert(args):
    src = Path(args.input)
    dst = Path(args.output)
    opts = _build_options(args)
    to_fmt = args.to_fmt
    try:
        detected = detect_format(src)
    except ValueError:
        detected = None
    from_fmt = args.from_fmt or detected or "auto"
    selection = _selection(args, "0")
    extract_media = bool(getattr(args, "extract_media", False))
    # .otioz / .dra 默认自动把能找回的素材封包（--no-copy-media 可关闭）
    if to_fmt in ("otioz", "dra") or dst.suffix.lower() in (".otioz", ".dra"):
        if not getattr(args, "no_copy_media", False):
            opts.copy_media = True
    results = _convert_multi(src, dst, to_fmt, opts, selection, extract_media)
    if args.json:
        print(json.dumps({
            "ok": True, "input": str(src), "from": from_fmt,
            "output": results[0]["output"],
            "outputs": [{
                "index": r["index"], "output": r["output"], "clips_dir": r["clips_dir"],
                "media_count": len(r["media_written"]),
                "media_relink": r.get("media_relink"),
                "timeline": _summary(r["timeline"], from_fmt),
            } for r in results],
        }, ensure_ascii=False, indent=2))
    else:
        for r in results:
            extra = f"（素材 {len(r['media_written'])} 个 -> {r['clips_dir']}）" if r["clips_dir"] else ""
            print(f"已转换: {src} ({from_fmt}) -> {r['output']} ({to_fmt or dst.suffix}){extra}")


def cmd_detect(args):
    print(json.dumps(detect_file(args.input), ensure_ascii=False, indent=2))


def cmd_timelines(args):
    from .formats.timelines import list_timelines

    items = list_timelines(args.input, args.from_fmt)
    print(json.dumps({"input": args.input, "count": len(items), "timelines": items}, ensure_ascii=False, indent=2))


def _plain(obj):
    """把 OTIO AnyDictionary / AnyVector 递归转成普通 dict/list。"""
    if hasattr(obj, "items") and hasattr(obj, "keys"):
        return {str(k): _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    if hasattr(obj, "__iter__"):
        try:
            return [_plain(v) for v in obj]
        except TypeError:
            pass
    return str(obj)


def cmd_inspect(args):
    fmt = args.from_fmt
    if fmt is None:
        try:
            fmt = detect_format(args.input)
        except ValueError:
            fmt = None
    if fmt in ("jypack", "draft") and (Path(args.input).is_dir() or args.input.lower().endswith(".jypack")):
        data = jianying.inspect_jypack(args.input)
    else:
        opts = _build_options(args)
        tl = read_timeline(args.input, fmt, opts)
        data = _summary(tl, fmt or "")
        data["metadata"] = _plain(tl.metadata)
    print(json.dumps(data, ensure_ascii=False, indent=2))


def cmd_jypack_list(args):
    payload = Path(args.file).read_bytes()
    if not jianying.is_zip_payload(payload):
        raise SystemExit("不是 JY/ZIP 容器")
    z, names, meta = jianying.open_zip_from_payload(payload)
    print(json.dumps({
        "file": args.file,
        "entry_count": len(names),
        "unpacked_size": meta["unpacked_size"],
        "jy_signature_counts": meta["jy_signature_counts"],
        "entries": [{"name": n, "size": z.getinfo(o).file_size,
                     "xml": n.lower().endswith(".xml")} for n, o in sorted(names.items())],
    }, ensure_ascii=False, indent=2))


def cmd_jypack_inspect(args):
    print(json.dumps(jianying.inspect_jypack(args.file), ensure_ascii=False, indent=2))


def cmd_jypack_extract(args):
    res = jianying.extract_jypack(
        args.file, args.out_dir,
        extract_media=not args.no_media,
        extract_xml=not args.no_xml,
    )
    report_path = Path(args.out_dir) / "otio-bridge-extract-report.json"
    report_path.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "out_dir": res["out_dir"], "written": len(res["written"]),
                      "report": str(report_path)}, ensure_ascii=False, indent=2))


def cmd_jypack_xml(args):
    """把 jypack / 剪映草稿转成 XML（或 otio），可选同时导出内部已有 xml 条目。"""
    fmt = {"fcpxml": "fcpxml", "fcp7xml": "xmeml", "xmeml": "xmeml", "otio": "otio"}.get(args.xml_format, args.xml_format)
    opts = _build_options(args)
    opts.fcpxml_version = args.fcpxml_version or opts.fcpxml_version
    results = _convert_jypack(args.file, args.output, fmt, opts,
                              _selection(args, "0"),
                              bool(getattr(args, "extract_media", False)))
    for r in results:
        extra = f"（素材 {len(r['media_written'])} 个 -> {r['clips_dir']}）" if r["clips_dir"] else ""
        print(f"已生成: {r['output']} ({fmt}){extra}")
    if args.also_extract_xml and Path(args.file).suffix.lower() in (".jypack", ".zip"):
        xml_dir = Path(args.output).with_suffix("")
        res = jianying.extract_xml_entries(args.file, xml_dir)
        print(json.dumps({"extracted_xml_entries": res}, ensure_ascii=False, indent=2))


def cmd_ui(args):
    from .web.server import cmd_detach, cmd_status, cmd_stop, run_server

    if getattr(args, "status", False):
        return cmd_status(args.host, args.port, args.data_dir)
    if getattr(args, "stop", False):
        return cmd_stop(args.host, args.port, args.data_dir)
    if getattr(args, "detach", False):
        return cmd_detach(args.host, args.port, args.data_dir, open_browser=not args.no_browser)
    run_server(host=args.host, port=args.port, data_dir=args.data_dir,
               open_browser=not args.no_browser)
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="otio-bridge",
        description="以 OpenTimelineIO 为中枢的时间线格式互转（FCPXML / xmeml / DRT / DRP / EDL / AAF / JYPACK / OTIOZ）",
    )
    ap.add_argument("--version", action="version", version=f"otio-bridge {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--fps", type=float, default=None, help="显式指定帧率（EDL/无帧率格式读取时；写 OTIOZ 时作为时间线帧率）")
        p.add_argument("--timeline-index", type=int, default=0, help="多时间线容器中选择第几条（drt/drp）")
        p.add_argument("--xml-source", choices=XML_SOURCE_CHOICES, default="auto",
                       help="XML 来源软件：auto 自动识别（默认）/ premiere / resolve / fcp7 / fcpx；决定按哪套软件特性映射变速/转场等")
        p.add_argument("--no-jianying", action="store_true",
                       help="写 .otioz 时关闭剪映优化，输出完整标准 OTIOZ（保留 effects / 转场 / 标记 / 原帧率）")
        p.add_argument("--approx", action="store_true",
                       help="实验性近似转换：目标表达不了的内容换成最接近的简单表达（曲线变速→常量、轨道标记→片段标记、不对称转场→对称等）")

    p = sub.add_parser("formats", help="列出支持的格式与别名")
    p.set_defaults(func=cmd_formats)

    p = sub.add_parser("convert", help="格式互转")
    p.add_argument("input")
    p.add_argument("output")
    p.add_argument("--from", dest="from_fmt", default=None, help="输入格式（默认按扩展名/内容识别）")
    p.add_argument("--to", dest="to_fmt", default=None, help="输出格式（默认按扩展名）")
    p.add_argument("--fcpxml-version", dest="fcpxml_version", default="1.7",
                   help="写 FCPXML 的版本，1.7–1.11（默认 1.7）")
    p.add_argument("--template-drp", default=None, help="写 .drp 时必需的真实 Resolve 工程模板")
    p.add_argument("--copy-media", action="store_true", help="写 .otioz / .dra 时把引用到的本地媒体封包（.otioz 默认开启）")
    p.add_argument("--no-copy-media", action="store_true", help="写 .otioz / .dra 时不封包素材")
    p.add_argument("--relink-dir", action="append", default=None,
                   help="素材原路径找不到时额外搜索的目录，可重复指定")
    p.add_argument("--media-map", default=None,
                   help="素材链接映射：JSON 字符串（{原媒体标识: 本地路径}）或 JSON 文件路径")
    p.add_argument("--relink-weak", action="store_true",
                   help="允许按帧数/时长/帧率/编码/文件名相似自动重链（默认只自动采用文件名一致）")
    p.add_argument("--base-dir", default=None, help="解析相对媒体路径的基准目录")
    p.add_argument("--drop-frame", action="store_true", help="EDL 使用丢帧时间码")
    p.add_argument("--no-drop-frame", action="store_true", help="EDL 使用非丢帧时间码")
    p.add_argument("--timelines", default=None,
                   help="多时间线选择：all 或逗号分隔的序号（如 0,2），用于 xmeml/fcpxml/prproj/drt/drp/aaf/jypack/剪映草稿；默认 0")
    p.add_argument("--jypack-timeline", default=None,
                   help="（同 --timelines）jypack 多时间线：0/1/… 或 all")
    p.add_argument("--extract-media", action="store_true",
                   help="jypack/剪映草稿输入时，把所选时间线用到的素材输出到输出同目录的 <timelineName>_clips/")
    p.add_argument("--json", action="store_true", help="输出转换摘要 JSON")
    common(p)
    p.set_defaults(func=cmd_convert)

    p = sub.add_parser("inspect", help="查看时间线/包的结构摘要")
    p.add_argument("input")
    p.add_argument("--from", dest="from_fmt", default=None)
    common(p)
    p.set_defaults(func=cmd_inspect)

    p = sub.add_parser("detect", help="判断文件格式与来源软件（XML 自动识别 Premiere / DaVinci / FCP）")
    p.add_argument("input")
    p.set_defaults(func=cmd_detect)

    p = sub.add_parser("timelines", help="列出输入文件里的所有时间线/序列（多时间线选择用）")
    p.add_argument("input")
    p.add_argument("--from", dest="from_fmt", default=None)
    p.add_argument("--xml-source", choices=XML_SOURCE_CHOICES, default="auto")
    p.set_defaults(func=cmd_timelines)

    jp = sub.add_parser("jypack", help="剪映 JYPACK 读取 / 提取")
    jsub = jp.add_subparsers(dest="jcmd", required=True)

    q = jsub.add_parser("list", help="列出 JYPACK 容器内文件")
    q.add_argument("file")
    q.set_defaults(func=cmd_jypack_list)

    q = jsub.add_parser("inspect", help="检查 JYPACK 并解析草稿摘要")
    q.add_argument("file")
    q.set_defaults(func=cmd_jypack_inspect)

    q = jsub.add_parser("extract", help="解包 JYPACK（媒体 / 内部 XML / 草稿 JSON）")
    q.add_argument("file")
    q.add_argument("out_dir")
    q.add_argument("--no-media", action="store_true", help="不解媒体文件")
    q.add_argument("--no-xml", action="store_true", help="不提取包内 .xml 条目")
    q.set_defaults(func=cmd_jypack_extract)

    q = jsub.add_parser("xml", help="把 JYPACK / 剪映草稿转换为 XML 时间线")
    q.add_argument("file")
    q.add_argument("output")
    q.add_argument("--xml-format", default="fcpxml", choices=["fcpxml", "fcp7xml", "xmeml", "otio"],
                   help="输出类型（默认 fcpxml；fcp7xml/xmeml 为 Premiere/DaVinci 通用 XML）")
    q.add_argument("--fcpxml-version", default="1.7")
    q.add_argument("--also-extract-xml", action="store_true", help="同时把包内已有 .xml 条目解到输出同级目录")
    q.add_argument("--timeline", default=None,
                   help="jypack 多时间线：0/1/… 选择一条，或 all 全部导出（默认 0）")
    q.add_argument("--timelines", default=None, help="（同 --timeline）all 或逗号分隔序号")
    q.add_argument("--extract-media", action="store_true",
                   help="把所选时间线用到的素材输出到输出同目录的 <timelineName>_clips/")
    common(q)
    q.set_defaults(func=cmd_jypack_xml)

    p = sub.add_parser("ui", help="启动 Web 控制台（任务列表 / 输出地址与文件名 / 重启与关闭服务）")
    p.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1，仅本机）")
    p.add_argument("--port", type=int, default=8790, help="监听端口（默认 8790）")
    p.add_argument("--data-dir", default=None, help="任务持久化目录（默认 ~/.otio_bridge_ui）")
    p.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    p.add_argument("--detach", action="store_true", help="后台启动并等待就绪（已运行则不重复启动）")
    p.add_argument("--stop", action="store_true", help="停止正在运行的服务")
    p.add_argument("--status", action="store_true", help="查看服务是否在运行")
    p.set_defaults(func=cmd_ui)

    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    try:
        rc = args.func(args)
    except (ValueError, FileNotFoundError, RuntimeError, KeyError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    # 子命令返回的整数退出码要透传（ui --status / --stop / --detach 依赖它，
    # start_ui / stop_ui 的 .bat 与 .command 脚本也靠它判断成败）
    return int(rc) if isinstance(rc, int) else 0


if __name__ == "__main__":
    raise SystemExit(main())
