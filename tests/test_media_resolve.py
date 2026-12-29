"""素材解析 / 重链 / 封包 测试。"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
import opentimelineio as otio

from timerliner.formats import read_timeline, write_timeline
from timerliner.formats.base import Options
from timerliner.media_resolve import (
    collect_media, plan_for_input, plan_media_for_timeline, relink_timeline,
    apply_media_map, score_candidate, describe_media, progress_snapshot,
)
from timerliner.otio_utils import new_clip, new_track, set_timeline_rate


def _tl_with(url: str, name: str = "A.mp4", frames: int = 50, fps: float = 25):
    tl = otio.schema.Timeline(name="素材测试")
    set_timeline_rate(tl, fps)
    v = new_track("V1", "Video")
    v.append(new_clip(name, rate=fps, start=0, duration=frames, url=url))
    tl.tracks.append(v)
    return tl


# ---------------------------------------------------------------- 评分逻辑

def test_score_candidate_frames_strong():
    exp = {"name": "original.mp4", "frames": 100, "file_frames": 100, "fps": 25,
           "codec": "h264", "width": 1920, "height": 1080}
    cand = {"name": "renamed_素材.mp4", "frames": 100, "fps": 25, "codec": "h264",
            "width": 1920, "height": 1080}
    score, reasons, strong = score_candidate(cand, exp, "video")
    assert strong and score >= 55
    assert any("总帧数吻合" in r for r in reasons)
    assert any("帧率一致" in r for r in reasons)
    assert any("编码一致" in r for r in reasons)


def test_score_candidate_too_short_rejected():
    exp = {"name": "a.mp4", "frames": 200, "fps": 25}
    cand = {"name": "a.mp4", "frames": 100, "fps": 25, "codec": "h264"}
    assert score_candidate(cand, exp, "video") is None


def test_score_candidate_weak_when_only_fps_matches():
    exp = {"name": "x.mp4", "frames": 500, "fps": 30}
    cand = {"name": "totally_different.mp4", "frames": 1000, "fps": 30, "codec": "hevc"}
    score, reasons, strong = score_candidate(cand, exp, "video")
    assert not strong
    assert any("帧率一致" in r for r in reasons)


# ---------------------------------------------------------------- 文件名重链

def test_plan_relinks_by_filename_and_apply(tmp_path):
    media_dir = tmp_path / "素材库"
    media_dir.mkdir()
    real = media_dir / "A.mp4"
    real.write_bytes(b"fake")
    # 输入放在单独目录，素材在另一目录，模拟「原目录找不到」
    in_dir = tmp_path / "输入"
    in_dir.mkdir()
    tl = _tl_with(r"Z:\不存在的目录\A.mp4")
    src = in_dir / "tl.otio"
    write_timeline(tl, src, "otio")

    # 无搜索目录：缺失
    plan = plan_for_input(src, None, [0], Options(), [])
    assert plan["total"] == 1 and plan["resolved"] == 0 and plan["missing"] == 1
    assert plan["items"][0]["status"] == "missing"

    # 添加搜索目录：按文件名重链
    plan = plan_for_input(src, None, [0], Options(), [str(media_dir)])
    assert plan["resolved"] == 1
    it = plan["items"][0]
    assert it["status"] == "name" and it["path"] == str(real)

    # relink_timeline 自动应用（CLI 默认行为）
    tl2 = read_timeline(src, "otio")
    rep = relink_timeline(tl2, src, Options(relink_dirs=[str(media_dir)]))
    assert rep["auto_relinked"] == 1 and rep["missing"] == 0
    url = tl2.tracks[0][0].media_reference.target_url
    assert Path(url) == real


def test_apply_media_map_by_key(tmp_path):
    real = tmp_path / "B.mp4"
    real.write_bytes(b"x")
    tl = _tl_with(r"Z:\gone\B.mp4", name="B.mp4")
    key = collect_media(tl)[0]["key"]
    n = apply_media_map(tl, {key: str(real)})
    assert n == 1
    assert Path(tl.tracks[0][0].media_reference.target_url) == real


# ---------------------------------------------------------------- 内容匹配（重命名）

@pytest.mark.skipif(not (Path(r"D:\PDEVs\otiotest").is_dir()), reason="时间码测试素材不存在")
def test_plan_renamed_media_produces_candidates(tmp_path):
    """文件名不同的素材：给出带评分与依据的候选（至少要有帧率/编码证据）。"""
    import shutil

    src_media = Path(r"D:\PDEVs\otiotest")
    renamed = tmp_path / "改名的素材"
    renamed.mkdir()
    first = next(src_media.glob("*.mp4"))
    shutil.copy2(first, renamed / "随便起的名字_01.mp4")
    tl = _tl_with(r"Z:\丢失\原文件名.mp4", name="原文件名.mp4", frames=100)
    src = tmp_path / "tl_renamed.otio"
    write_timeline(tl, src, "otio")

    plan = plan_for_input(src, None, [0], Options(), [str(renamed)])
    it = plan["items"][0]
    assert it["status"] in ("strong", "weak")
    assert it["candidates"], "应给出候选素材"
    cand = it["candidates"][0]
    assert cand["frames"] is not None and cand["fps"] is not None
    assert cand["score"] > 0
    # 弱匹配不允许未确认自动应用
    tl2 = read_timeline(src, "otio")
    rep = relink_timeline(tl2, src, Options(relink_dirs=[str(renamed)]))
    if it["status"] == "weak":
        assert rep["auto_relinked"] == 0


# ---------------------------------------------------------------- OTIOZ 封包

def test_otioz_packages_media_from_other_directories(tmp_path):
    """素材不在输出目录下也要进包（相对路径 -> media/<文件名>）。"""
    outside = tmp_path / "别的目录" / "原始素材"
    outside.mkdir(parents=True)
    for name in ("A.mp4", "B.mp4"):
        (outside / name).write_bytes(b"media-" + name.encode())
    tl = otio.schema.Timeline(name="封包测试")
    set_timeline_rate(tl, 25)
    v = new_track("V1", "Video")
    v.append(new_clip("A.mp4", rate=25, start=0, duration=25, url=str(outside / "A.mp4")))
    v.append(new_clip("B.mp4", rate=25, start=0, duration=25, url=str(outside / "B.mp4")))
    tl.tracks.append(v)

    out_dir = tmp_path / "输出"
    out_dir.mkdir()
    out = out_dir / "pack.otioz"
    write_timeline(tl, out, "otioz", Options(copy_media=True))

    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert "media/A.mp4" in names and "media/B.mp4" in names
        assert z.read("media/A.mp4") == b"media-A.mp4"
        doc = json.loads(z.read("content.otio"))
    clip = doc["tracks"]["children"][0]["children"][0]
    refs = clip.get("media_references") or {"DEFAULT_MEDIA": clip.get("media_reference")}
    assert next(iter(refs.values()))["target_url"] == "media/A.mp4"


# ---------------------------------------------------------------- DRA 封包

REAL_DRP = Path(r"C:\Users\caojiayang\Downloads\新建项目 7.drp")
REAL_DRA = Path(r"C:\Users\caojiayang\Downloads\新建项目 7.dra")


@pytest.mark.skipif(not REAL_DRP.is_file(), reason="真实 DRP 样本不存在")
def test_dra_archive_copies_media_and_points_to_mediafiles(tmp_path):
    tl = read_timeline(REAL_DRA if REAL_DRA.is_dir() else REAL_DRP, None, Options())
    out = tmp_path / "输出 封包.dra"
    write_timeline(tl, out, "dra", Options(template=str(REAL_DRP), copy_media=True))
    assert (out / "project.drp").is_file()
    media = list((out / "MediaFiles").glob("*"))
    assert media, "MediaFiles 应复制进被引用的素材"
    # 读回：project.drp 里的 MediaFilePath 指向 MediaFiles
    import zipfile as zf
    with zf.ZipFile(out / "project.drp") as z:
        seq = [n for n in z.namelist() if n.lower().startswith("seqcontainer/")][0]
        text = z.read(seq).decode("utf-8", "replace")
    assert "MediaFiles" in text
    tl2 = read_timeline(out, None, Options())
    assert tl2.name == tl.name


# ---------------------------------------------------------------- Web 任务参数

def test_task_spec_media_pack_options(tmp_path):
    from timerliner.web.server import build_task_spec, build_command

    sample = Path(__file__).resolve().parent / "fixtures" / "sample_timeline.fcpxml"
    src = tmp_path / "sample.otio"
    write_timeline(read_timeline(sample, "fcpxml"), src, "otio")
    outdir = tmp_path / "out"

    # 默认：OTIOZ 自动封包
    spec = build_task_spec({"kind": "convert", "input": str(src), "outputDir": str(outdir),
                            "outputName": "pack", "toFormat": "otioz"})
    assert spec["to_format"] == "otioz"
    assert spec["options"]["copy_media"] is True
    cmd = build_command(spec)
    assert "--copy-media" in cmd and "--no-copy-media" not in cmd

    # 显式关闭
    spec2 = build_task_spec({"kind": "convert", "input": str(src), "outputDir": str(outdir),
                             "outputName": "pack2", "toFormat": "otioz",
                             "options": {"copyMedia": False}})
    assert spec2["options"]["copy_media"] is False
    assert "--no-copy-media" in build_command(spec2)

    # 素材重链参数透传
    spec3 = build_task_spec({
        "kind": "convert", "input": str(src), "outputDir": str(outdir),
        "outputName": "pack3", "toFormat": "otioz",
        "options": {"relinkDirs": [str(tmp_path)], "mediaMap": {"a.mp4": str(tmp_path / "a.mp4")},
                    "relinkWeak": True},
    })
    cmd3 = build_command(spec3)
    assert "--relink-dir" in cmd3 and str(tmp_path) in cmd3
    assert "--media-map" in cmd3
    assert "--relink-weak" in cmd3
    assert spec3["options"]["media_map"] == {"a.mp4": str(tmp_path / "a.mp4")}


def test_web_media_plan_endpoint(tmp_path):
    """Web /api/media/plan：缺失素材 -> 加搜索目录后按文件名重链；可确认 mapping 并提交任务。"""
    requests = pytest.importorskip("requests")
    from .test_web import UIServer, _wait_task

    media_dir = tmp_path / "素材库"
    media_dir.mkdir()
    real = media_dir / "A.mp4"
    real.write_bytes(b"fake")
    in_dir = tmp_path / "输入"
    in_dir.mkdir()
    src = in_dir / "tl.otio"
    write_timeline(_tl_with(r"Z:\不存在的目录\A.mp4"), src, "otio")

    srv = UIServer(tmp_path)
    try:
        srv.wait_health()
        base = srv.base

        r = requests.get(base + "/api/media/plan", params={"path": str(src)}, timeout=30)
        assert r.status_code == 200, r.text
        plan = r.json()
        assert plan["total"] == 1 and plan["missing"] == 1
        key = plan["items"][0]["key"]

        r = requests.get(base + "/api/media/plan",
                         params={"path": str(src), "relinkDir": str(media_dir)}, timeout=30)
        assert r.status_code == 200, r.text
        plan = r.json()
        assert plan["resolved"] == 1 and plan["items"][0]["status"] == "name"
        assert plan["items"][0]["path"] == str(real)

        # 用户确认的 mapping + relinkDirs 提交任务 -> 封包成功
        r = requests.post(base + "/api/tasks", json={
            "kind": "convert", "input": str(src),
            "outputDir": str(tmp_path / "out"), "outputName": "pack", "toFormat": "otioz",
            "options": {"copyMedia": True, "mediaMap": {key: str(real)},
                        "relinkDirs": [str(media_dir)]},
        }, timeout=10)
        assert r.status_code == 201, r.text
        task = _wait_task(base, r.json()["task"]["id"], timeout=60)
        assert task["status"] == "succeeded", (task.get("error"), task.get("log", "")[-500:])
        out = Path(task["output"])
        assert out.is_file()
        with zipfile.ZipFile(out) as z:
            assert "media/A.mp4" in z.namelist()
            doc = json.loads(z.read("content.otio"))
        clip = doc["tracks"]["children"][0]["children"][0]
        refs = clip.get("media_references") or {"DEFAULT_MEDIA": clip.get("media_reference")}
        assert next(iter(refs.values()))["target_url"] == "media/A.mp4"
    finally:
        srv.close()


# ---------------------------------------------------------------- 搜索视图用到的统计与属性

def test_plan_reports_scanned_count_and_progress(tmp_path):
    """搜索文件夹后给出「已扫描多少媒体文件」，计划结束后进度不再算正在处理。"""
    media_dir = tmp_path / "素材库"
    media_dir.mkdir()
    (media_dir / "A.mp4").write_bytes(b"fake")
    (media_dir / "B.mov").write_bytes(b"fake")
    (media_dir / "说明.txt").write_text("x", encoding="utf-8")
    in_dir = tmp_path / "输入"
    in_dir.mkdir()
    src = in_dir / "tl.otio"
    write_timeline(_tl_with(r"Z:\不存在的目录\A.mp4"), src, "otio")

    plan = plan_for_input(src, None, [0], Options(), [str(media_dir)])
    assert plan["scanned"] == 2  # 只统计媒体文件
    assert str(media_dir) in plan["search_dirs"]
    snap = progress_snapshot()
    assert snap["active"] is False
    assert set(("phase", "dir", "scanned", "probed", "elapsed")) <= set(snap)

    # 没有搜索目录时也返回 0，而不是缺字段
    plan0 = plan_for_input(src, None, [0], Options(), [])
    assert plan0["scanned"] == 0


def test_describe_media_reports_attributes(tmp_path):
    """手动选择的文件也能拿到属性（没有 ffprobe 时属性为空但字段齐全）。"""
    f = tmp_path / "手动选的.mp4"
    f.write_bytes(b"fake")
    info = describe_media(f)
    for key in ("path", "name", "frames", "fps", "duration", "codec", "width", "height",
                "timecode", "size", "mtime", "bitrate", "sample_rate", "channels"):
        assert key in info, key
    assert info["name"] == "手动选的.mp4" and info["size"] == 4 and info["mtime"]
    with pytest.raises(ValueError):
        describe_media(tmp_path / "不存在.mp4")
