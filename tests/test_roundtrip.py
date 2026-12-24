import json
import struct
import zipfile
from fractions import Fraction
from pathlib import Path

import opentimelineio as otio
import pytest

from otio_bridge.formats import jianying
from otio_bridge.formats import read_timeline, write_timeline
from otio_bridge.formats.base import Options
from otio_bridge.otio_utils import new_clip, new_track, set_timeline_rate, timeline_rate
from otio_bridge.timecode import format_timecode, parse_timecode

from .sample import make_sample_timeline


def _clips(tl):
    out = []
    for t in tl.tracks:
        cur = 0
        for it in t:
            dur = int(round(it.duration().value)) if it.source_range else 0
            if isinstance(it, otio.schema.Clip):
                out.append((t.name, it.name, cur, dur,
                            int(round(it.source_range.start_time.value)) if it.source_range else 0))
            cur += dur
    return out


def test_timecode_roundtrip():
    assert parse_timecode("01:00:00:00", 25) == 25 * 3600
    assert format_timecode(25 * 3600, 25) == "01:00:00:00"
    tc = format_timecode(25 * 3600 + 90000, 25)
    assert parse_timecode(tc, 25) == 25 * 3600 + 90000
    # 29.97 丢帧
    tc_df = format_timecode(1800, 29.97, drop_frame=True)
    assert ";" in tc_df
    assert parse_timecode(tc_df, 29.97) == 1800


def test_fcpxml_roundtrip(tmp_path):
    tl = make_sample_timeline()
    p = tmp_path / "demo.fcpxml"
    write_timeline(tl, p, "fcpxml", Options(fcpxml_version="1.7"))
    text = p.read_text(encoding="utf-8")
    assert 'version="1.7"' in text
    assert "<asset-clip" in text and "connected" not in text

    back = read_timeline(p, "fcpxml")
    assert back.name == "Demo Timeline"
    assert float(timeline_rate(back)) == 25.0
    assert len(back.tracks) == 3
    clips = _clips(back)
    assert ("V1", "A.mp4", 0, 50, 25) in clips
    assert ("V1", "B.mp4", 75, 75, 0) in clips
    assert ("V2", "title.png", 25, 60, 0) in clips
    assert ("A1", "music.wav", 0, 150, 10) in clips


def test_fcpxml_version_option(tmp_path):
    tl = make_sample_timeline()
    p = tmp_path / "v19.fcpxml"
    write_timeline(tl, p, "fcpxml", Options(fcpxml_version="1.9"))
    assert 'version="1.9"' in p.read_text(encoding="utf-8")


def test_xmeml_roundtrip(tmp_path):
    tl = make_sample_timeline()
    p = tmp_path / "demo.xml"
    write_timeline(tl, p, "xmeml")
    text = p.read_text(encoding="utf-8")
    assert "<xmeml" in text and "<pathurl>media/A.mp4</pathurl>" in text

    back = read_timeline(p)  # 自动识别 xml
    assert back.name == "Demo Timeline"
    clips = _clips(back)
    assert ("V1", "A.mp4", 0, 50, 25) in clips
    assert ("V1", "B.mp4", 75, 75, 0) in clips
    assert ("V2", "title.png", 25, 60, 0) in clips
    assert ("A1", "music.wav", 0, 150, 10) in clips


def test_edl_roundtrip(tmp_path):
    tl = make_sample_timeline()
    # CMX3600 只有单层视频通道，去掉 V2 后再做往返
    tl.tracks.remove(tl.tracks[1])
    p = tmp_path / "demo.edl"
    write_timeline(tl, p, "edl", Options(fps=25))
    text = p.read_text(encoding="utf-8")
    assert "TITLE: Demo Timeline" in text
    assert "* FROM CLIP NAME: A.mp4" in text

    back = read_timeline(p, "edl", Options(fps=25))
    assert len(back.tracks) == 2  # CMX3600 只有一条视频通道 + 一条音频通道
    clips = _clips(back)
    names = [c[1] for c in clips]
    assert "A.mp4" in names and "B.mp4" in names and "music.wav" in names
    a = [c for c in clips if c[1] == "A.mp4"][0]
    assert a[2] == 0 and a[3] == 50 and a[4] == 25
    b = [c for c in clips if c[1] == "B.mp4"][0]
    assert b[2] == 75 and b[3] == 75


def test_edl_drop_frame_2997(tmp_path):
    rate = Fraction(30000, 1001)
    tl = otio.schema.Timeline(name="DF Demo")
    set_timeline_rate(tl, rate)
    tr = new_track("V1", "Video")
    tr.append(new_clip("A.mp4", rate=rate, start=0, duration=60, url="media/A.mp4"))
    tl.tracks.append(tr)

    p = tmp_path / "df.edl"
    write_timeline(tl, p, "edl", Options(fps=29.97, drop_frame=True))
    text = p.read_text(encoding="utf-8")
    assert "FCM: DROP FRAME" in text
    assert "01:00:00;00" in text  # 丢帧分隔符 + 1 小时基准

    back = read_timeline(p, "edl", Options(fps=29.97))
    clips = _clips(back)
    assert len(clips) == 1
    assert clips[0][1] == "A.mp4" and clips[0][2] == 0 and clips[0][3] == 60

    # 非丢帧：同一 29.97 帧率下分隔符为 ':'
    p2 = tmp_path / "ndf.edl"
    write_timeline(tl, p2, "edl", Options(fps=29.97, drop_frame=False))
    t2 = p2.read_text(encoding="utf-8")
    assert "FCM: NON-DROP FRAME" in t2
    assert "01:00:00:00" in t2


def test_drt_roundtrip(tmp_path):
    tl = make_sample_timeline()
    p = tmp_path / "demo.drt"
    write_timeline(tl, p, "drt")
    assert zipfile.is_zipfile(p)

    back = read_timeline(p, "drt")
    assert float(timeline_rate(back)) == 25.0
    clips = _clips(back)
    assert ("V1", "A.mp4", 0, 50, 25) in clips
    assert ("V1", "B.mp4", 75, 75, 0) in clips
    assert ("V2", "title.png", 25, 60, 0) in clips
    assert ("A1", "music.wav", 0, 150, 10) in clips


def test_drp_write_requires_template(tmp_path):
    tl = make_sample_timeline()
    with pytest.raises(ValueError, match="template-drp"):
        write_timeline(tl, tmp_path / "x.drp", "drp")


def test_otioz_roundtrip(tmp_path):
    tl = make_sample_timeline()
    p = tmp_path / "demo.otioz"
    write_timeline(tl, p, "otioz")
    with zipfile.ZipFile(p) as z:
        assert "content.otio" in z.namelist()
    back = read_timeline(p, "otioz")
    assert back.name == "Demo Timeline"
    assert _clips(back) == _clips(tl)


def test_aaf_roundtrip(tmp_path):
    pytest.importorskip("aaf2")
    tl = make_sample_timeline()
    p = tmp_path / "demo.aaf"
    write_timeline(tl, p, "aaf")
    back = read_timeline(p, "aaf")
    assert float(timeline_rate(back)) == 25.0
    clips = _clips(back)
    assert ("V1", "A.mp4", 0, 50, 25) in clips
    assert ("V1", "B.mp4", 75, 75, 0) in clips
    assert ("A1", "music.wav", 0, 150, 10) in clips
    # 媒体定位器可解析出目标 URL
    urls = [c[4] for c in clips]
    assert any("A.mp4" in u for u in [c[1] for c in clips])


# ---------------------------------------------------------------------------
# 剪映 JYPACK / 草稿
# ---------------------------------------------------------------------------

def _make_draft():
    return {
        "id": "draft-demo-001",
        "name": "剪映草稿 Demo",
        "fps": 30,
        "duration": 5_000_000,
        "canvas_config": {"width": 1920, "height": 1080, "ratio": "16:9"},
        "materials": {
            "videos": [
                {"id": "mv1", "name": "a.mp4",
                 "path": "##_draftpath_placeholder_xyz_##\\media\\a.mp4"}
            ],
            "audios": [
                {"id": "ma1", "name": "music.wav",
                 "path": "##_draftpath_placeholder_xyz_##/media/music.wav"}
            ],
            "texts": [
                {"id": "mt1", "content": json.dumps({"text": "你好，剪映"}), "font_size": 5,
                 "alignment": "center"}
            ],
        },
        "tracks": [
            {"type": "video", "name": "V1", "segments": [
                {"id": "s1", "material_id": "mv1",
                 "target_timerange": {"start": 0, "duration": 2_000_000},
                 "source_timerange": {"start": 1_000_000, "duration": 2_000_000}}
            ]},
            {"type": "text", "name": "T1", "segments": [
                {"id": "s2", "material_id": "mt1",
                 "target_timerange": {"start": 1_000_000, "duration": 3_000_000}}
            ]},
            {"type": "audio", "name": "A1", "segments": [
                {"id": "s3", "material_id": "ma1",
                 "target_timerange": {"start": 0, "duration": 5_000_000},
                 "source_timerange": {"start": 0, "duration": 5_000_000}}
            ]},
        ],
    }


def _make_jypack(path: Path):
    draft = _make_draft()
    buf = path.with_suffix(".plain.zip")
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("draft_content.json", json.dumps(draft, ensure_ascii=False).encode("utf-8"))
        z.writestr("draft_meta_info.json", b"{}")
        z.writestr("media/a.mp4", b"fake-video")
        z.writestr("target_draft.xml", b"<draft/>")
    raw = buf.read_bytes()
    for a, b in [(b"PK\x03\x04", b"JY\x03\x04"), (b"PK\x01\x02", b"JY\x01\x02"),
                 (b"PK\x05\x06", b"JY\x05\x06")]:
        raw = raw.replace(a, b)
    path.write_bytes(raw)
    buf.unlink()
    return path


def test_jypack_inspect_and_convert(tmp_path):
    jp = _make_jypack(tmp_path / "demo.jypack")
    info = jianying.inspect_jypack(jp)
    assert info["container"]["crc_valid"] is True
    assert info["container"]["xml_entries"] == ["target_draft.xml"]
    assert info["timeline"]["timeline_encrypted"] is False
    assert info["timeline"]["name"] == "剪映草稿 Demo"
    assert info["timeline"]["track_count"] == 3

    tl = read_timeline(jp, "jypack")
    assert float(timeline_rate(tl)) == 30.0
    clips = _clips(tl)
    assert ("V1", "a.mp4", 0, 60, 30) in clips
    assert any(c[1] == "你好，剪映" and c[2] == 30 and c[3] == 90 for c in clips)
    assert ("A1", "music.wav", 0, 150, 0) in clips
    # 占位符路径已清理
    assert any(c[4] == 0 for c in clips)


def test_jypack_extract_and_xml(tmp_path):
    jp = _make_jypack(tmp_path / "demo.jypack")
    out = tmp_path / "extracted"
    res = jianying.extract_jypack(jp, out)
    assert (out / "draft_content.json").is_file()
    assert (out / "media" / "a.mp4").read_bytes() == b"fake-video"
    assert (out / "target_draft.xml").is_file()
    assert len(res["written"]) >= 4

    # 生成 XML 时间线
    from otio_bridge.cli import main
    xml_out = tmp_path / "demo.xml"
    code = main(["jypack", "xml", str(jp), str(xml_out), "--xml-format", "fcp7xml"])
    assert code == 0
    assert "<xmeml" in xml_out.read_text(encoding="utf-8")


def test_encrypted_draft_detection(tmp_path):
    jp = tmp_path / "encrypted.jypack"
    with zipfile.ZipFile(jp, "w") as z:
        z.writestr("draft_content.json", b"\x01\x02\x03not-json")
    raw = jp.read_bytes()
    for a, b in [(b"PK\x03\x04", b"JY\x03\x04"), (b"PK\x01\x02", b"JY\x01\x02"),
                 (b"PK\x05\x06", b"JY\x05\x06")]:
        raw = raw.replace(a, b)
    jp.write_bytes(raw)
    info = jianying.inspect_jypack(jp)
    assert info["timeline"]["timeline_encrypted"] is True
    with pytest.raises(jianying.EncryptedDraftError):
        jianying.load_draft(jp)
