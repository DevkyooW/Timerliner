"""DRA 项目存档（project.drp + MediaFiles/）读取/媒体重链/多时间线/素材提取测试。"""
from __future__ import annotations

import shutil
import tempfile
import zipfile
from pathlib import Path

import pytest
import opentimelineio as otio

from otio_bridge.formats import detect_format, read_timeline, write_timeline, HANDLERS
from otio_bridge.formats.base import Options
from otio_bridge.formats import resolve as resolve_mod
from otio_bridge.formats import timelines as timelines_mod

REAL_DRA = Path(r"C:\Users\caojiayang\Downloads\新建项目 7.dra")
REAL_DRP = Path(r"C:\Users\caojiayang\Downloads\新建项目 7.drp")


def _make_dra(root: Path, with_media: bool = True, drp_name: str = "project.drp",
              media_name: str = "clip 一.mp4", drp: Path | None = None):
    root.mkdir(parents=True, exist_ok=True)
    if drp is None:
        raise ValueError("need drp")
    shutil.copy2(drp, root / drp_name)
    if with_media:
        mf = root / "MediaFiles"
        mf.mkdir()
        (mf / media_name).write_bytes(b"fake-media")
    return root


def test_dra_registered():
    h = HANDLERS["dra"]
    assert h.can_read and h.can_write
    assert ".dra" in h.extensions


@pytest.mark.skipif(not REAL_DRP.is_file(), reason="真实 DRP 样本不存在")
def test_dra_detect_and_timelines(tmp_path):
    dra = _make_dra(tmp_path / "新建项目 8.dra", drp=REAL_DRP)
    assert detect_format(dra) == "dra"
    items = timelines_mod.list_timelines(dra)
    assert len(items) >= 1
    tl = read_timeline(dra, None, Options())
    assert tl.name
    assert tl.metadata["resolve"]["container"] == "dra"
    info = resolve_mod.dra_info(dra)
    assert info["has_media"] and info["media_count"] == 1


@pytest.mark.skipif(not REAL_DRP.is_file(), reason="真实 DRP 样本不存在")
def test_dra_relinks_missing_media_by_filename(tmp_path):
    # 构造一个工程：MediaFilePath 指向不存在的盘，但 DRA 的 MediaFiles 里有同名文件
    src = REAL_DRP
    broken = tmp_path / "broken.drp"
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(broken, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename.lower().startswith("seqcontainer/"):
                text = data.decode("utf-8", "replace")
                text = text.replace("D:\\PDEVs\\otiotest\\", "Z:\\不存在的盘\\")
                text = text.replace("D:/PDEVs/otiotest/", "Z:/不存在的盘/")
                data = text.encode("utf-8")
            zout.writestr(info, data)

    dra = _make_dra(tmp_path / "中文 目录.dra", drp=broken, media_name="tc_24000.mp4")
    tl = read_timeline(dra, None, Options())
    urls = [str(u) for u in resolve_mod._timeline_media_urls(tl)]
    media_dir = str((dra / "MediaFiles").resolve()).lower()
    assert any(media_dir in u.lower() and u.lower().endswith("tc_24000.mp4") for u in urls)
    relinked = [
        c for c in tl.find_children(otio.schema.Clip)
        if c.metadata.get("resolve", {}).get("relinked_from_dra") is True
    ]
    assert relinked


@pytest.mark.skipif(not REAL_DRP.is_file(), reason="真实 DRP 样本不存在")
def test_dra_write_with_template_and_copy_media(tmp_path):
    dra = _make_dra(tmp_path / "src.dra", drp=REAL_DRP, media_name="tc_24000.mp4")
    tl = read_timeline(dra, None, Options())
    out = tmp_path / "out 输出.dra"
    opts = Options(template=str(REAL_DRP), copy_media=True)
    write_timeline(tl, out, "dra", opts)
    assert (out / "project.drp").is_file()
    assert zipfile.is_zipfile(out / "project.drp")
    assert (out / "MediaFiles").is_dir()
    # 读回
    tl2 = read_timeline(out, None, Options())
    assert tl2.name == tl.name


@pytest.mark.skipif(not REAL_DRP.is_file(), reason="真实 DRP 样本不存在")
def test_dra_write_requires_template(tmp_path):
    dra = _make_dra(tmp_path / "src.dra", drp=REAL_DRP)
    tl = read_timeline(dra, None, Options())
    with pytest.raises(ValueError):
        write_timeline(tl, tmp_path / "x.dra", "dra", Options())


@pytest.mark.skipif(not REAL_DRA.is_dir(), reason="真实 DRA 样本不存在")
def test_dra_web_preview_and_target_rule(tmp_path):
    from otio_bridge.web.server import preview_file, build_task_spec

    pv = preview_file(REAL_DRA)
    assert pv["ok"] and pv["format"] == "dra" and pv["name"] == "Timeline 1"

    with pytest.raises(ValueError):
        build_task_spec({"kind": "convert", "input": str(REAL_DRA),
                         "outputDir": str(tmp_path), "outputName": "out",
                         "toFormat": "dra"})
    if REAL_DRP.is_file():
        spec = build_task_spec({"kind": "convert", "input": str(REAL_DRA),
                                "outputDir": str(tmp_path), "outputName": "out",
                                "toFormat": "dra",
                                "options": {"templateDrp": str(REAL_DRP)}})
        assert spec["output"].endswith("out.dra")
        assert spec["to_format"] == "dra"


@pytest.mark.skipif(not REAL_DRA.is_dir(), reason="真实 DRA 样本不存在")
def test_real_dra_read_relink_and_extract(tmp_path):
    from otio_bridge.cli import _convert_multi

    tl = read_timeline(REAL_DRA, None, Options())
    assert tl.name == "Timeline 1"
    info = resolve_mod.dra_info(REAL_DRA)
    assert info["has_media"] and info["media_count"] == 11

    out = tmp_path / "out.otio"
    results = _convert_multi(REAL_DRA, out, "otio", Options(), "0", extract_media=True)
    assert out.is_file()
    clips_dir = Path(results[0]["clips_dir"])
    assert clips_dir.is_dir()
    written = results[0]["media_written"]
    assert len(written) > 0
    for w in written:
        assert Path(w).is_file()
