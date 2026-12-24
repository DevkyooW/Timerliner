"""JYPACK 多时间线 / 素材提取 / 原生文件选择器。"""
import json
import os
import zipfile
from pathlib import Path

import pytest

from timerliner.cli import main
from timerliner.formats import jianying
from timerliner.web.server import build_command, build_task_spec, pick_path


def _draft(name: str, media_rel: str, mat_id: str) -> dict:
    return {
        "id": "id-" + name,
        "name": name,
        "fps": 30,
        "duration": 3_000_000,
        "canvas_config": {"ratio": "16:9", "width": 1920, "height": 1080},
        "materials": {
            "videos": [{
                "id": mat_id,
                "name": Path(media_rel).name,
                "path": "##_draftpath_placeholder_abc_##\\" + media_rel.replace("/", "\\"),
            }]
        },
        "tracks": [{
            "type": "video", "name": "V1",
            "segments": [{
                "id": "seg-" + mat_id, "material_id": mat_id,
                "target_timerange": {"start": 0, "duration": 3_000_000},
                "source_timerange": {"start": 0, "duration": 3_000_000},
            }],
        }],
    }


def make_jypack(path: Path) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("draft_a/draft_content.json", json.dumps(_draft("TimelineA", "media/a.mp4", "ma"), ensure_ascii=False))
        z.writestr("draft_b/draft_content.json", json.dumps(_draft("TimelineB", "media/b.mp4", "mb"), ensure_ascii=False))
        z.writestr("draft_b/draft_meta_info.json", "{}")
        z.writestr("media/a.mp4", b"AAAA")
        z.writestr("media/b.mp4", b"BBBB")
        z.writestr("media/unused.mp4", b"CCCC")
    return path


def test_list_timelines_and_inspect(tmp_path):
    jp = make_jypack(tmp_path / "multi.jypack")
    tls = jianying.list_timelines(jp)
    assert [t["name"] for t in tls] == ["TimelineA", "TimelineB"]
    assert [t["index"] for t in tls] == [0, 1]

    info = jianying.inspect_jypack(jp)
    assert info["container"]["has_media"] is True
    assert info["container"]["media_count"] == 3
    assert info["timeline_count"] == 2
    assert [t["name"] for t in info["timelines"]] == ["TimelineA", "TimelineB"]

    d0, i0 = jianying.load_draft(jp, 0)
    d1, i1 = jianying.load_draft(jp, 1)
    assert d0["name"] == "TimelineA" and i0["timeline_index"] == 0 and i0["timeline_count"] == 2
    assert d1["name"] == "TimelineB" and i1["timeline_index"] == 1
    with pytest.raises(ValueError, match="序号"):
        jianying.load_draft(jp, 5)


def test_extract_media_for_selected_timeline_only(tmp_path):
    jp = make_jypack(tmp_path / "multi.jypack")
    draft_b, _ = jianying.load_draft(jp, 1)
    out = tmp_path / "TimelineB_clips"
    written = jianying.extract_media_for_draft(jp, draft_b, out, 1)
    assert sorted(p.name for p in out.iterdir()) == ["b.mp4"]
    assert (out / "b.mp4").read_bytes() == b"BBBB"
    assert len(written) == 1 and written[0]["entry"] == "media/b.mp4"


def test_jypack_xml_single_timeline_with_clips_dir(tmp_path):
    jp = make_jypack(tmp_path / "multi.jypack")
    out_xml = tmp_path / "out" / "timeline.xml"
    code = main(["jypack", "xml", str(jp), str(out_xml),
                 "--xml-format", "fcp7xml", "--timeline", "1", "--extract-media"])
    assert code == 0
    assert out_xml.is_file()
    assert "<xmeml" in out_xml.read_text(encoding="utf-8")
    clips = out_xml.parent / "TimelineB_clips"
    assert clips.is_dir()
    assert sorted(p.name for p in clips.iterdir()) == ["b.mp4"]


def test_jypack_xml_all_timelines(tmp_path):
    jp = make_jypack(tmp_path / "multi.jypack")
    out_xml = tmp_path / "out" / "cut.xml"
    code = main(["jypack", "xml", str(jp), str(out_xml),
                 "--xml-format", "fcp7xml", "--timeline", "all", "--extract-media"])
    assert code == 0
    assert (tmp_path / "out" / "cut_TimelineA.xml").is_file()
    assert (tmp_path / "out" / "cut_TimelineB.xml").is_file()
    assert (tmp_path / "out" / "TimelineA_clips" / "a.mp4").read_bytes() == b"AAAA"
    assert sorted(p.name for p in (tmp_path / "out" / "TimelineB_clips").iterdir()) == ["b.mp4"]


def test_convert_jypack_timeline_option(tmp_path):
    jp = make_jypack(tmp_path / "multi.jypack")
    out_xml = tmp_path / "out" / "one.xml"
    code = main(["convert", str(jp), str(out_xml),
                 "--jypack-timeline", "0", "--extract-media"])
    assert code == 0
    assert out_xml.is_file()
    clips = out_xml.parent / "TimelineA_clips"
    assert clips.is_dir() and sorted(p.name for p in clips.iterdir()) == ["a.mp4"]


def test_convert_jypack_all_timelines(tmp_path):
    jp = make_jypack(tmp_path / "multi.jypack")
    out_xml = tmp_path / "out" / "all.xml"
    code = main(["convert", str(jp), str(out_xml),
                 "--jypack-timeline", "all", "--extract-media"])
    assert code == 0
    assert (tmp_path / "out" / "all_TimelineA.xml").is_file()
    assert (tmp_path / "out" / "all_TimelineB.xml").is_file()
    assert (tmp_path / "out" / "TimelineA_clips" / "a.mp4").is_file()
    assert (tmp_path / "out" / "TimelineB_clips" / "b.mp4").is_file()


def test_web_task_spec_jypack_options(tmp_path):
    jp = make_jypack(tmp_path / "multi.jypack")
    out = tmp_path / "out"
    spec = build_task_spec({
        "kind": "convert", "input": str(jp), "outputDir": str(out),
        "outputName": "x.xml", "toFormat": "auto",
        "options": {"jypackTimeline": "all", "jypackExtractMedia": True},
    })
    # all → 解析成 0,1，多时间线输出到 <stem>_timelines 目录
    assert spec["options"]["timelines"] == "0,1"
    assert spec["output_is_dir"] is True
    assert spec["output_is_dir"] is True
    assert Path(spec["output"]).parent.name == "x_timelines"
    assert spec["options"]["jypack_extract_media"] is True
    cmd = build_command(spec)
    assert "--extract-media" in cmd
    i = cmd.index("--timelines")
    assert cmd[i + 1] == "0,1"

    spec = build_task_spec({
        "kind": "convert", "input": str(jp), "outputDir": str(out),
        "outputName": "y.xml", "toFormat": "auto",
        "options": {"jypackTimeline": 1, "jypackExtractMedia": False},
    })
    assert spec["options"]["timelines"] == "1"
    assert spec["output_is_dir"] is False
    cmd = build_command(spec)
    i = cmd.index("--timelines")
    assert cmd[i + 1] == "1"
    assert "--extract-media" not in cmd

    with pytest.raises(ValueError, match="时间线"):
        build_task_spec({
            "kind": "convert", "input": str(jp), "outputDir": str(out),
            "outputName": "z.xml", "toFormat": "auto",
            "options": {"jypackTimeline": "abc"},
        })


def test_pick_path_stub(monkeypatch):
    monkeypatch.setenv("OTIO_BRIDGE_PICK_STUB", str(Path("C:/tmp/stub.otio")))
    r = pick_path("file")
    assert r["path"] == str(Path("C:/tmp/stub.otio"))
    assert r["cancelled"] is False and r["fallback"] is False


def test_static_ui_native_picker_and_jypack_panel():
    root = Path(__file__).resolve().parents[1]
    static = root / "src" / "timerliner" / "web" / "static"
    html = (static / "index.html").read_text(encoding="utf-8")
    js = (static / "app.js").read_text(encoding="utf-8")
    assert 'id="wrap-jypack"' in html and 'id="jp-media"' in html
    # 多时间线复选下拉（显示 id + 名称）+ 全部勾选
    assert 'id="wrap-timelines"' in html and 'id="tl-menu"' in html and 'id="tl-all"' in html
    assert 'id="tl-toggle"' in html and 'id="tl-summary"' in html
    assert "/api/pick" in js and "openNativePicker" in js
    assert "/api/timelines" in js and "renderTimelines" in js
    assert "/api/jypack/inspect" in js and "jypackExtractMedia" in js
    # 浏览按钮不再直接打开网页内浏览器，而是优先调用原生选择器
    assert 'addEventListener("click", () => openNativePicker' in js
