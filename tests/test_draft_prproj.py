"""剪映工程草稿文件夹读取（含加密草稿离线解密）与 Premiere .prproj 双向转换。"""
import base64
import gzip
import json
import tempfile
from pathlib import Path

import opentimelineio as otio
import pytest

from otio_bridge.formats import detect_format, read_timeline, write_timeline
from otio_bridge.formats.base import Options
from otio_bridge.formats.detect import detect_file

from .sample import make_sample_timeline

OFFSETS = (0x00, 0x07, 0x14, 0x21, 0x28, 0x2F, 0x3B, 0x42, 0x4C, 0x59, 0x63, 0x7F)


def _make_draft(name: str, media_path: str = "C:/media/a.mp4") -> str:
    return json.dumps({
        "id": "00000000-0000-0000-0000-000000000001",
        "duration": 5_000_000,
        "fps": 25,
        "canvas_config": {"ratio": "16:9", "width": 1920, "height": 1080},
        "materials": {"videos": [{"id": "mat-v", "type": "video", "path": media_path, "material_name": "a.mp4"}]},
        "tracks": [{
            "type": "video", "name": "V1",
            "segments": [{
                "id": "seg-1", "material_id": "mat-v",
                "target_timerange": {"start": 0, "duration": 5_000_000},
                "source_timerange": {"start": 0, "duration": 5_000_000},
            }],
        }],
    }, ensure_ascii=False).encode("utf-8")


def _encrypt_draft(plain: bytes) -> bytes:
    """按剪映 6.0+ 的 AES-256-GCM 夹带格式生成密文（加密测试夹具）。"""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    key = b"K" * 32
    iv = b"I" * 16
    raw = AESGCM(key).encrypt(iv, plain, None)  # ciphertext || tag
    text = base64.b64encode(raw).decode("latin1")
    filler = (key + iv).decode("latin1")  # 48 chars
    for i, o in enumerate(OFFSETS):
        text = text[:o] + filler[i * 4:(i + 1) * 4] + text[o:]
    return text.encode("latin1")


def make_draft_folder(root: Path) -> Path:
    d = root / "12月21日"
    (d / "Timelines" / "T1").mkdir(parents=True)
    (d / "Resources" / "combination").mkdir(parents=True)
    (d / "Timelines" / "project.json").write_text(json.dumps({
        "main_timeline_id": "T1",
        "timelines": [{"id": "T1", "name": "时间线01", "is_marked_delete": False}],
    }, ensure_ascii=False), encoding="utf-8")
    (d / "Timelines" / "T1" / "draft_content.json").write_bytes(_encrypt_draft(_make_draft("时间线01")))
    (d / "draft_content.json").write_bytes(_encrypt_draft(_make_draft("时间线01")))
    (d / "Resources" / "combination" / "voice.aac").write_bytes(b"AUDIO")
    (d / "draft_meta_info.json").write_bytes(_encrypt_draft(json.dumps({"draft_name": "12月21日"}, ensure_ascii=False).encode("utf-8")))
    return d


# ------------------------------------------------------------------ 剪映草稿文件夹

def test_decrypt_real_sample_if_present():
    p = Path(r"D:\jydraft\JianyingPro Drafts\12月21日")
    if not p.is_dir():
        pytest.skip("本机没有 12月21日 样例草稿")
    assert detect_format(p) == "draft"
    tls = __import__("otio_bridge.formats.jianying", fromlist=["x"]).list_timelines(p)
    assert tls and tls[0]["name"]
    tl = read_timeline(p)
    assert len(tl.tracks) >= 1


def test_draft_folder_read_and_inspect(tmp_path):
    from otio_bridge.formats import jianying

    d = make_draft_folder(tmp_path)
    assert detect_format(d) == "draft"
    det = detect_file(d)
    assert det["format"] == "draft" and det["label"]

    tls = jianying.list_timelines(d)
    assert len(tls) == 1
    assert tls[0]["name"] == "时间线01"
    assert tls[0]["encrypted"] is False  # 已能离线解密

    tl = read_timeline(d)
    assert tl.name == "时间线01"
    assert len(tl.tracks) == 1
    clips = [it for it in tl.tracks[0] if isinstance(it, otio.schema.Clip)]
    assert len(clips) == 1
    assert clips[0].media_reference.target_url.endswith("a.mp4")

    info = jianying.inspect_jypack(d)
    assert info["kind"] == "draft_folder"
    assert info["container"]["has_media"] is True
    assert info["container"]["media_count"] == 1
    assert info["timeline_count"] == 1


def test_draft_folder_to_xml_with_clips(tmp_path):
    from otio_bridge.cli import main

    d = make_draft_folder(tmp_path)
    out = tmp_path / "out" / "draft.xml"
    code = main(["convert", str(d), str(out), "--extract-media"])
    assert code == 0
    assert out.is_file() and "<xmeml" in out.read_text(encoding="utf-8")
    clips_dir = out.parent / "时间线01_clips"
    assert clips_dir.is_dir()
    assert [p.name for p in clips_dir.iterdir()] == ["voice.aac"]


def test_sample_draft_folder_cli_if_present(tmp_path):
    src = Path(r"D:\jydraft\JianyingPro Drafts\12月21日")
    if not src.is_dir():
        pytest.skip("本机没有 12月21日 样例草稿")
    out = tmp_path / "t.xml"
    code = __import__("otio_bridge.cli", fromlist=["main"]).main(["convert", str(src), str(out)])
    assert code == 0 and out.is_file()


# ------------------------------------------------------------------ prproj

def test_prproj_roundtrip(tmp_path):
    tl = make_sample_timeline()
    p = tmp_path / "demo.prproj"
    write_timeline(tl, p, "prproj")
    raw = p.read_bytes()
    assert raw[:2] == b"\x1f\x8b"
    assert detect_format(p) == "prproj"
    assert detect_file(p)["app"] == "premiere"

    xml = gzip.decompress(raw).decode("utf-8")
    assert "<PremiereData" in xml and "<Sequence" in xml

    back = read_timeline(p)
    assert back.name == "Demo Timeline"
    assert len(back.tracks) == 3
    v1 = back.tracks[0]
    names = [getattr(i, "name", "?") for i in v1]
    assert names == ["A.mp4", "Gap", "B.mp4"]
    c = v1[0]
    assert int(round(c.source_range.start_time.value)) == 25
    assert int(round(c.source_range.duration.value)) == 50
    assert c.media_reference.target_url.endswith("A.mp4")
    a1 = back.tracks[2]
    assert a1.kind == otio.schema.TrackKind.Audio
    assert back.metadata["otio_bridge"]["prproj_import"]["mapped"]["clips"] == 4


def test_prproj_speed_and_transition(tmp_path):
    tl = otio.schema.Timeline(name="Speed & Trans")
    from otio_bridge.otio_utils import new_clip, new_track, set_timeline_rate

    set_timeline_rate(tl, 25)
    tr = new_track("V1", "Video")
    c1 = new_clip("a.mp4", rate=25, start=0, duration=50, url="C:/media/a.mp4")
    c1.effects.append(otio.schema.LinearTimeWarp(name="Speed", time_scalar=2.0))
    c2 = new_clip("b.mp4", rate=25, start=0, duration=50, url="C:/media/b.mp4")
    trans = otio.schema.Transition(
        name="Cross Dissolve", transition_type=otio.schema.TransitionTypes.SMPTE_Dissolve,
        in_offset=otio.opentime.RationalTime(12, 25), out_offset=otio.opentime.RationalTime(12, 25))
    tr.append(c1)
    tr.append(trans)
    tr.append(c2)
    tl.tracks.append(tr)
    p = tmp_path / "spd.prproj"
    write_timeline(tl, p, "prproj")
    back = read_timeline(p)
    v1 = back.tracks[0]
    kinds = [type(i).__name__ for i in v1]
    assert kinds == ["Clip", "Transition", "Clip"]
    bc1 = v1[0]
    speeds = [float(e.time_scalar) for e in bc1.effects if isinstance(e, otio.schema.LinearTimeWarp)]
    assert speeds == [2.0]
    btr = v1[1]
    assert btr.name == "Cross Dissolve"
    assert btr.transition_type == otio.schema.TransitionTypes.SMPTE_Dissolve


def test_prproj_convert_cli(tmp_path):
    from otio_bridge.cli import main

    src = tmp_path / "in.fcpxml"
    write_timeline(make_sample_timeline(), src, "fcpxml")
    out = tmp_path / "out.prproj"
    assert main(["convert", str(src), str(out)]) == 0
    assert out.is_file()
    back = tmp_path / "back.otio"
    assert main(["convert", str(out), str(back)]) == 0
    assert back.is_file()
