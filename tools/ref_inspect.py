"""参考文件结构检查器：打印 OTIO / OTIOZ / xmeml / FCPXML / DRT 的结构摘要。

用法：
    python tools/ref_inspect.py <文件或目录> [--samples N] [--full]

用于对比不同软件导出的同一工程，找出各自携带的信息（效果、变速、转场、标记、metadata 等）。
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
import zipfile
from pathlib import Path


def _short(obj, n=400):
    try:
        s = json.dumps(obj, ensure_ascii=False)
    except Exception:
        s = str(obj)
    return s if len(s) <= n else s[:n] + f"...(+{len(s) - n})"


def _walk(obj, fn, path=""):
    if isinstance(obj, dict):
        fn(obj, path)
        for k, v in obj.items():
            _walk(v, fn, f"{path}/{k}")
    elif isinstance(obj, list):
        for v in obj:
            _walk(v, fn, path)


def summarize_otio(obj, samples=3, full=False):
    print("== OTIO ==")
    print("root keys:", sorted(obj.keys()))
    print("OTIO_SCHEMA:", obj.get("OTIO_SCHEMA"), "| name:", obj.get("name"))
    print("global_start_time:", obj.get("global_start_time"))
    md = obj.get("metadata") or {}
    print("metadata namespaces:", sorted(md.keys()))
    for k, v in md.items():
        print(f"  metadata.{k}:", _short(v, 1200 if full else 300))

    schema_keys = collections.defaultdict(set)
    effects = collections.Counter()
    effect_samples = []
    transitions = []
    markers = []
    rates = collections.Counter()
    ref_schemas = collections.Counter()
    ref_keys = collections.defaultdict(set)
    urls = []

    def visit(o, path):
        schema = str(o.get("OTIO_SCHEMA") or "")
        if schema:
            schema_keys[schema].update(o.keys())
        if schema == "RationalTime.1":
            rates[o.get("rate")] += 1
        if schema.startswith("ExternalReference") or schema.startswith("MissingReference") \
                or schema.startswith("ImageSequenceReference") or schema.startswith("GeneratorReference"):
            ref_schemas[schema] += 1
            ref_keys[schema].update(o.keys())
            if o.get("target_url"):
                urls.append(str(o["target_url"]))
        for eff in o.get("effects") or []:
            if isinstance(eff, dict):
                effects[str(eff.get("OTIO_SCHEMA"))] += 1
                if len(effect_samples) < samples:
                    effect_samples.append(eff)
        if schema.startswith("Transition."):
            transitions.append(o)
        for mk in o.get("markers") or []:
            if isinstance(mk, dict):
                markers.append((path, mk))

    _walk(obj, visit)
    print("schema key sets:")
    for s in sorted(schema_keys):
        print(f"  {s}: {sorted(schema_keys[s])}")
    print("RationalTime rates:", dict(rates))
    print("media reference schemas:", dict(ref_schemas))
    for s in sorted(ref_keys):
        print(f"  {s} keys: {sorted(ref_keys[s])}")
    print("distinct target_url:", len(set(urls)), "| samples:", urls[:samples])
    print("effects:", dict(effects))
    for eff in effect_samples:
        print("  effect sample:", _short(eff, 600 if full else 300))
    print("transitions:", len(transitions))
    for tr in transitions[:samples]:
        print("  transition:", _short(tr, 800 if full else 400))
    print("markers:", len(markers))
    for path, mk in markers[:samples]:
        print(f"  marker at {path}:", _short(mk, 500 if full else 250))

    tracks = obj.get("tracks") or {}
    print("stack keys:", sorted(tracks.keys()))
    print("stack metadata:", _short(tracks.get("metadata"), 800))
    print("track count:", len(tracks.get("children") or []))
    shown = 0
    for t in tracks.get("children") or []:
        kids = t.get("children") or []
        hist = collections.Counter(str(c.get("OTIO_SCHEMA")) for c in kids)
        print(f"  track {t.get('name')!r} kind={t.get('kind')} items={len(kids)} {dict(hist)} "
              f"keys={sorted(k for k in t.keys() if k != 'children')}")
        if t.get("metadata"):
            print("    track metadata:", _short(t.get("metadata"), 400))
        for c in kids:
            if shown >= samples:
                break
            if str(c.get("OTIO_SCHEMA", "")).startswith("Clip"):
                print("    clip sample:", _short(c, 3000 if full else 1200))
                shown += 1


def summarize_xml(path: Path, samples=2, full=False):
    import xml.etree.ElementTree as ET

    print("== XML ==")
    raw = path.read_text(encoding="utf-8", errors="replace")
    print("size:", len(raw))
    print("head:", raw[:300].replace("\n", " "))
    root = ET.fromstring(raw)

    def local(tag):
        return tag.split("}", 1)[-1] if "}" in tag else tag

    hist = collections.Counter()
    for el in root.iter():
        hist[local(el.tag)] += 1
    print("tag histogram:", dict(hist.most_common(60)))
    seq = root if local(root.tag) == "sequence" else None
    if seq is None:
        for el in root.iter():
            if local(el.tag) == "sequence":
                seq = el
                break
    if seq is not None:
        print("sequence attrib:", seq.attrib)
        for child in seq:
            if local(child.tag) in ("name", "duration", "rate", "timecode", "in", "out"):
                print(f"  seq/{local(child.tag)}:", (child.text or "").strip(), child.attrib,
                      _short({local(c.tag): (c.text or "").strip() for c in child}, 200))
        media = next((c for c in seq if local(c.tag) == "media"), None)
        if media is not None:
            for grp in media:
                tracks = [c for c in grp if local(c.tag) == "track"]
                print(f"  media/{local(grp.tag)}: {len(tracks)} tracks")
                for tr in tracks[:4]:
                    items = collections.Counter(local(c.tag) for c in tr)
                    print(f"    track {tr.attrib} {dict(items)}")
                    for c in tr:
                        if local(c.tag) == "clipitem" and samples > 0:
                            samples -= 1
                            print("      clipitem:", _short(
                                {local(x.tag): ((x.text or "").strip() or _short({local(y.tag): (y.text or "").strip() for y in x}, 300))
                                 for x in c}, 4000 if full else 1500))
    eff_names = collections.Counter()
    for el in root.iter():
        if local(el.tag) == "effect":
            nm = next((c.text for c in el if local(c.tag) == "name"), "")
            eid = next((c.text for c in el if local(c.tag) == "effectid"), "")
            cat = next((c.text for c in el if local(c.tag) == "effectcategory"), "")
            eff_names[(nm, eid, cat)] += 1
    if eff_names:
        print("effects:", dict(eff_names))
    flt = collections.Counter()
    for el in root.iter():
        if local(el.tag) == "filter":
            flt[next((c.text for c in el if local(c.tag) == "effect"), {}).attrib.get("id", "?")
                if False else (el.findtext("effect/name") or el.findtext("effect/effectid") or "?")] += 1
    if flt:
        print("filters:", dict(flt))
    for el in root.iter():
        if local(el.tag) == "transitionitem":
            print("transitionitem sample:", _short({local(x.tag): (x.text or "").strip() for x in el}, 600))
            break


def summarize_fcpxml(path: Path, samples=3, full=False):
    import xml.etree.ElementTree as ET

    print("== FCPXML ==")
    p = path / "Info.fcpxml" if path.is_dir() else path
    if not p.is_file():
        cands = sorted(path.glob("*.fcpxml")) + sorted(path.glob("*.xml"))
        if not cands:
            print("no fcpxml found in", path)
            return
        p = cands[0]
    print("file:", p)
    raw = p.read_text(encoding="utf-8", errors="replace")
    print("size:", len(raw))
    print("head:", raw[:300].replace("\n", " "))
    root = ET.fromstring(raw)

    def local(tag):
        return tag.split("}", 1)[-1] if "}" in tag else tag

    print("root:", local(root.tag), root.attrib)
    hist = collections.Counter()
    for el in root.iter():
        hist[local(el.tag)] += 1
    print("tag histogram:", dict(hist.most_common(60)))
    for res in root:
        if local(res.tag) == "resources":
            for r in res:
                print(f"  resource {local(r.tag)}:", _short(dict(r.attrib), 300))
                for c in r:
                    if local(c.tag) in ("format", "media", "bookmark"):
                        print("     ", local(c.tag), _short(dict(c.attrib), 200),
                              _short({local(x.tag): dict(x.attrib) for x in c}, 300))
    for el in root.iter():
        if local(el.tag) == "spine":
            print("spine children:", collections.Counter(local(c.tag) for c in el))
            for c in el:
                if samples <= 0:
                    break
                samples -= 1
                print(f"  spine/{local(c.tag)}:", _short(dict(c.attrib), 1200 if full else 500))
                for sub in c:
                    print(f"     sub {local(sub.tag)}:", _short(dict(sub.attrib), 400))
                for sub in c.iter():
                    if local(sub.tag) in ("timeMap", "timept", "adjust-volume", "adjust-blend",
                                          "adjust-conform", "adjust-transform", "adjust-crop",
                                          "filter-video", "filter-audio", "transition", "audio-channel-source"):
                        print(f"     interesting {local(sub.tag)}:", _short(dict(sub.attrib), 400))
            break
    for el in root.iter():
        if local(el.tag) in ("timeMap",):
            print("timeMap sample:", _short({local(x.tag): dict(x.attrib) for x in el}, 800))
            break


def summarize_drt(path: Path, samples=2, full=False):
    import xml.etree.ElementTree as ET

    print("== DRT ==")
    print("size:", path.stat().st_size)
    try:
        with zipfile.ZipFile(path) as z:
            for i in z.infolist():
                print(f"  entry {i.filename} {i.file_size}")
            for i in z.infolist():
                if i.filename.lower().endswith(".xml") and samples > 0:
                    samples -= 1
                    raw = z.read(i.filename).decode("utf-8", errors="replace")
                    print(f"-- {i.filename} head:", raw[:300].replace("\n", " "))
                    try:
                        root = ET.fromstring(raw)
                    except Exception as exc:
                        print("   parse failed:", exc)
                        continue

                    def local(tag):
                        return tag.split("}", 1)[-1] if "}" in tag else tag

                    hist = collections.Counter()
                    for el in root.iter():
                        hist[local(el.tag)] += 1
                    print("   tag histogram:", dict(hist.most_common(50)))
                    for el in root.iter():
                        if local(el.tag) in ("Sequence", "Sm2Sequence", "Timeline"):
                            print("   sequence-ish:", local(el.tag), _short(dict(el.attrib), 400))
                            for c in list(el)[:8]:
                                print("      ", local(c.tag), _short(dict(c.attrib), 300), (c.text or "").strip()[:80])
                            break
    except zipfile.BadZipFile:
        raw = path.read_bytes()
        print("not a zip; head bytes:", raw[:200])


def load_otio_doc(path: Path):
    """读 .otio / .otioz（取 content.otio）返回 JSON dict。"""
    if path.suffix.lower() in (".otioz", ".zip"):
        with zipfile.ZipFile(path) as z:
            name = "content.otio" if "content.otio" in z.namelist() else next(
                (n for n in z.namelist() if n.lower().endswith(".otio")), None)
            if name is None:
                raise ValueError("no .otio inside")
            return json.loads(z.read(name).decode("utf-8-sig"))
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _rt(rt):
    if not isinstance(rt, dict):
        return "-"
    try:
        v = float(rt.get("value") or 0)
        r = float(rt.get("rate") or 0)
    except (TypeError, ValueError):
        return "?"
    return f"{v:g}@{r:.3f}"


def _fx_names(item):
    out = []
    for eff in item.get("effects") or []:
        if not isinstance(eff, dict):
            continue
        md = eff.get("metadata") or {}
        label = ""
        for ns, v in md.items():
            if isinstance(v, dict):
                for key in ("Effect Name", "Name", "effect_name", "name"):
                    if v.get(key):
                        label = f"{ns}:{v.get(key)}"
                        break
            if label:
                break
        out.append(label or str(eff.get("effect_name") or eff.get("OTIO_SCHEMA")))
    return out


def digest(obj):
    """把 OTIO JSON 压成可逐行对比的文本（每条轨道项一行）。"""
    lines = []
    md = obj.get("metadata") or {}
    lines.append(f"TL name={obj.get('name')!r} gst={_rt(obj.get('global_start_time'))} "
                 f"meta={sorted(md.keys())} keys={sorted(obj.keys())}")
    tracks = obj.get("tracks") or {}
    lines.append(f"STACK keys={sorted(tracks.keys())} fx={_fx_names(tracks)} "
                 f"markers={len(tracks.get('markers') or [])}")
    for ti, t in enumerate(tracks.get("children") or []):
        tmd = t.get("metadata") or {}
        lines.append(f"T{ti} {t.get('name')!r} kind={t.get('kind')} enabled={t.get('enabled')} "
                     f"meta={json.dumps(tmd, ensure_ascii=False, sort_keys=True)} "
                     f"fx={_fx_names(t)} markers={len(t.get('markers') or [])}")
        for ii, c in enumerate(t.get("children") or []):
            schema = str(c.get("OTIO_SCHEMA") or "?")
            sr = c.get("source_range") or {}
            ref = ""
            if schema.startswith("Clip"):
                refs = c.get("media_references")
                if isinstance(refs, dict):
                    for k, r in refs.items():
                        ref = (f"{k}:{r.get('target_url')}|avail={_rt((r.get('available_range') or {}).get('duration'))}"
                               f"|bounds={'y' if r.get('available_image_bounds') else 'n'}")
                        break
                elif isinstance(c.get("media_reference"), dict):
                    r = c["media_reference"]
                    ref = f"{r.get('target_url')}|avail={_rt((r.get('available_range') or {}).get('duration'))}"
            extra = ""
            if schema.startswith("Transition"):
                extra = (f" type={c.get('transition_type')} in={_rt(c.get('in_offset'))} "
                         f"out={_rt(c.get('out_offset'))} name={c.get('name')!r}")
            lines.append(f"  {ti}.{ii} {schema} {c.get('name')!r} start={_rt(sr.get('start_time'))} "
                         f"dur={_rt(sr.get('duration'))} enabled={c.get('enabled')} fx={_fx_names(c)} "
                         f"markers={len(c.get('markers') or [])} ref={ref}{extra}")
    return lines


def flatten(obj, prefix="", out=None):
    out = {} if out is None else out
    if isinstance(obj, dict):
        for k, v in obj.items():
            flatten(v, f"{prefix}/{k}", out)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            flatten(v, f"{prefix}[{i}]", out)
    else:
        out[prefix] = obj
    return out


def deep_diff(a, b, ignore=("source_app", "color"), limit=60):
    fa, fb = flatten(a), flatten(b)
    only_a = sorted(k for k in fa if k not in fb and not any(f"/{i}" in k for i in ignore))
    only_b = sorted(k for k in fb if k not in fa and not any(f"/{i}" in k for i in ignore))
    changed = sorted(k for k in fa if k in fb and fa[k] != fb[k]
                     and not any(f"/{i}" in k for i in ignore))
    print(f"leaves: A={len(fa)} B={len(fb)} | only_in_A={len(only_a)} only_in_B={len(only_b)} changed={len(changed)}")
    for title, keys, src in (("only in A", only_a, fa), ("only in B", only_b, fb), ("changed", changed, None)):
        if not keys:
            continue
        print(f"-- {title} ({len(keys)}) --")
        for k in keys[:limit]:
            if src is not None:
                print(f"   {k} = {src[k]!r}"[:300])
            else:
                print(f"   {k}: {fa[k]!r} -> {fb[k]!r}"[:300])
        if len(keys) > limit:
            print(f"   ... +{len(keys) - limit} more")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--samples", type=int, default=3)
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--digest", action="store_true", help="输出可逐行对比的时间线摘要")
    ap.add_argument("--diff-with", help="与另一个 .otio/.otioz 做摘要 diff")
    ap.add_argument("--deep-diff", help="与另一个 .otio/.otioz 做逐字段深比较")
    args = ap.parse_args(argv)
    p = Path(args.path)
    suffix = p.suffix.lower()
    if args.deep_diff:
        deep_diff(load_otio_doc(p), load_otio_doc(Path(args.deep_diff)))
        return 0
    if args.digest or args.diff_with:
        obj = load_otio_doc(p)
        lines = digest(obj)
        if args.diff_with:
            import difflib
            other = digest(load_otio_doc(Path(args.diff_with)))
            for line in difflib.unified_diff(lines, other, fromfile=str(p), tofile=args.diff_with, lineterm="", n=1):
                print(line)
        else:
            print("\n".join(lines))
        return 0
    if suffix == ".otioz" or suffix == ".zip":
        with zipfile.ZipFile(p) as z:
            print("zip entries:")
            for i in z.infolist():
                print(f"  {i.filename} {i.file_size}")
            name = "content.otio" if "content.otio" in z.namelist() else next(
                (n for n in z.namelist() if n.lower().endswith(".otio")), None)
            if name is None:
                print("no .otio inside")
                return 1
            obj = json.loads(z.read(name).decode("utf-8-sig"))
        summarize_otio(obj, args.samples, args.full)
    elif suffix == ".otio":
        summarize_otio(json.loads(p.read_text(encoding="utf-8-sig")), args.samples, args.full)
    elif suffix in (".fcpxml", ".fcpxmld"):
        summarize_fcpxml(p, args.samples, args.full)
    elif suffix == ".xml":
        summarize_xml(p, args.samples, args.full)
    elif suffix == ".drt":
        summarize_drt(p, args.samples, args.full)
    else:
        print("unknown suffix:", suffix)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
