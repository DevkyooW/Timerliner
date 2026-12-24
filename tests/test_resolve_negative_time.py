"""Resolve 导出 xmeml 的 start/end=-1（转场/变速片段）回推与 OTIOZ 时间参数校验。"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
import opentimelineio as otio

from otio_bridge.formats import read_timeline, write_timeline
from otio_bridge.formats.base import Options
from otio_bridge.otio_utils import new_clip, new_gap, new_track, set_timeline_rate

XMEML_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE xmeml>
<xmeml version="5">
  <sequence>
    <name>Timeline 1 (Resolve)</name>
    <duration>{seq_duration}</duration>
    <rate><timebase>24</timebase><ntsc>FALSE</ntsc></rate>
    <timecode><string>00:00:00:00</string><frame>0</frame><rate><timebase>24</timebase><ntsc>FALSE</ntsc></rate></timecode>
    <media>
      <video>
        <track>
          <transitionitem>
            <rate><timebase>24</timebase><ntsc>FALSE</ntsc></rate>
            <start>144</start><end>168</end><alignment>start</alignment>
            <effect><name>Cross Dissolve</name><effectid>Cross Dissolve</effectid>
              <effecttype>transition</effecttype><mediatype>video</mediatype></effect>
          </transitionitem>
          <clipitem id="A 0">
            <name>A.mp4</name><duration>4356</duration>
            <rate><timebase>24</timebase><ntsc>FALSE</ntsc></rate>
            <start>-1</start><end>-1</end><enabled>TRUE</enabled>
            <in>145</in><out>298</out>
            <file id="A 2">
              <duration>4352</duration><name>A.mp4</name>
              <pathurl>file://localhost/D:/media/A.mp4</pathurl>
              <rate><timebase>24</timebase><ntsc>TRUE</ntsc></rate>
            </file>
          </clipitem>
          <transitionitem>
            <rate><timebase>24</timebase><ntsc>FALSE</ntsc></rate>
            <start>285</start><end>309</end><alignment>center</alignment>
            <effect><name>Cross Dissolve</name><effectid>Cross Dissolve</effectid>
              <effecttype>transition</effecttype><mediatype>video</mediatype></effect>
          </transitionitem>
          <clipitem id="B 0">
            <name>B.mp4</name><duration>4356</duration>
            <rate><timebase>24</timebase><ntsc>FALSE</ntsc></rate>
            <start>-1</start><end>468</end><enabled>TRUE</enabled>
            <in>0</in><out>171</out>
            <file id="B 2">
              <duration>4356</duration><name>B.mp4</name>
              <pathurl>file://localhost/D:/media/B.mp4</pathurl>
              <rate><timebase>24</timebase><ntsc>FALSE</ntsc></rate>
            </file>
            <filter>
              <enabled>TRUE</enabled><start>0</start><end>4356</end>
              <effect>
                <name>Time Remap</name><effectid>timeremap</effectid>
                <effecttype>motion</effecttype><mediatype>video</mediatype>
                <parameter><name>speed</name><parameterid>speed</parameterid><value>96.8749</value></parameter>
                <parameter><name>reverse</name><parameterid>reverse</parameterid><value>FALSE</value></parameter>
                <parameter><name>variablespeed</name><parameterid>variablespeed</parameterid><value>1</value></parameter>
                <parameter>
                  <name>graphdict</name><parameterid>graphdict</parameterid>
                  <keyframe><when>0</when><value>0</value></keyframe>
                  <keyframe><when>142</when><value>120.085</value></keyframe>
                  <keyframe><when>460</when><value>366.5</value></keyframe>
                </parameter>
              </effect>
            </filter>
          </clipitem>
          <clipitem id="C 0">
            <name>C.mp4</name><duration>4356</duration>
            <rate><timebase>24</timebase><ntsc>FALSE</ntsc></rate>
            <start>500</start><end>520</end><enabled>TRUE</enabled>
            <in>0</in><out>20</out>
            <file id="C 2">
              <duration>4356</duration><name>C.mp4</name>
              <pathurl>file://localhost/D:/media/C.mp4</pathurl>
              <rate><timebase>24</timebase><ntsc>FALSE</ntsc></rate>
            </file>
          </clipitem>
        </track>
      </video>
      <audio></audio>
    </media>
  </sequence>
</xmeml>
"""


def _write_xmeml(tmp_path, seq_duration=520):
    p = tmp_path / "resolve.xml"
    p.write_text(XMEML_TEMPLATE.format(seq_duration=seq_duration), encoding="utf-8")
    return p


def _items(track):
    out = []
    for it in track:
        if isinstance(it, otio.schema.Transition):
            out.append(("transition", None, None))
        else:
            out.append((type(it).__name__, round(it.source_range.start_time.value),
                        round(it.source_range.duration.value)))
    return out


def test_resolve_negative_start_end_reconstructed(tmp_path):
    """start=-1/end=-1 的片段要按相邻转场切点回推位置与时长，不能出现 0 时长片段。"""
    tl = read_timeline(_write_xmeml(tmp_path), None, Options())
    track = tl.tracks[0]
    items = _items(track)
    # Gap(144) + Transition(入0/出24) + A(153) + Transition(12/12) + B(171，变速曲线) + Gap(32) + C(20)
    assert items[0][0] == "Gap" and items[0][2] == 144
    assert items[1][0] == "transition"
    assert items[2][0] == "Clip" and items[2][2] == 153 and items[2][1] == 145
    assert items[3][0] == "transition"
    assert items[4][0] == "Clip" and items[4][2] == 171
    assert items[5][0] == "Gap" and items[5][2] == 32
    assert items[6][0] == "Clip" and items[6][2] == 20
    transitions = [it for it in track if isinstance(it, otio.schema.Transition)]
    assert len(transitions) == 2
    assert int(transitions[0].in_offset.value) == 0 and int(transitions[0].out_offset.value) == 24
    assert int(transitions[1].in_offset.value) == 12 and int(transitions[1].out_offset.value) == 12
    cur = 0
    for it in track:
        if isinstance(it, otio.schema.Transition):
            continue
        assert it.source_range.duration.value > 0
        cur += it.source_range.duration.value


def test_variable_speed_not_misread_as_constant(tmp_path):
    """Resolve Time Remap 的 variablespeed=1 是变速曲线标志，不能把 96.8749 读成 0.01。"""
    from otio_bridge.otio_utils import effect_speed_curve

    tl = read_timeline(_write_xmeml(tmp_path), None, Options())
    track = tl.tracks[0]
    clips = [it for it in track if isinstance(it, otio.schema.Clip)]
    b = [c for c in clips if c.name == "B.mp4"][0]
    # 变速曲线 -> 保留为曲线效果（不产生 0.01 的 LinearTimeWarp）
    assert not [e for e in b.effects if isinstance(e, otio.schema.LinearTimeWarp)]
    curves = [effect_speed_curve(e) for e in b.effects]
    curves = [c for c in curves if c]
    assert len(curves) == 1 and len(curves[0]["keyframes"]) == 3
    rep = tl.metadata["otio_bridge"]["xmeml_import"]
    assert rep["mapped"]["speed_curve"] == 1
    assert not any(d.get("kind") == "speed_ramp" for d in rep["dropped"])
    # 源入点 = 曲线在「切点」处的值（xmeml 的 in=0 写在转场起点，切点再往里 12 帧）
    assert b.source_range.start_time.value == pytest.approx(10.148, abs=0.01)


def test_otioz_has_no_zero_duration_items(tmp_path):
    """写 OTIOZ 时兜底剔除 0 时长片段（剪映报「时间参数无效」）。"""
    tl = otio.schema.Timeline(name="zero test")
    set_timeline_rate(tl, 24)
    v = new_track("V1", "Video")
    v.append(new_gap(10, 24))
    v.append(new_clip("A.mp4", rate=24, start=0, duration=0, url="media/A.mp4"))
    v.append(new_clip("B.mp4", rate=24, start=0, duration=20, url="media/B.mp4"))
    tl.tracks.append(v)
    out = tmp_path / "zero.otioz"
    write_timeline(tl, out, "otioz", Options(jianying=True))
    with zipfile.ZipFile(out) as z:
        text = z.read("content.otio").decode("utf-8")
        doc = json.loads(text)
    assert "otioz_dropped_zero_duration" in text
    kids = doc["tracks"]["children"][0]["children"]
    assert all((k.get("source_range") or {}).get("duration", {}).get("value", 0) > 0 for k in kids)
    names = [k.get("name") for k in kids]
    assert "A.mp4" not in names and "B.mp4" in names


def test_otioz_media_resolves_file_url_on_windows(tmp_path):
    """file://localhost/D:/... 形式的媒体路径要能解析到本地并封包（Windows 盘符）。"""
    import os
    if os.name != "nt":
        pytest.skip("Windows 路径")
    drive = Path(tmp_path.drive + "/")
    real = tmp_path / "media_src" / "A.mp4"
    real.parent.mkdir(parents=True)
    real.write_bytes(b"x")
    url = "file://localhost/" + str(real).replace("\\", "/")
    tl = otio.schema.Timeline(name="url test")
    set_timeline_rate(tl, 24)
    v = new_track("V1", "Video")
    v.append(new_clip("A.mp4", rate=24, start=0, duration=20, url=url))
    tl.tracks.append(v)
    out = tmp_path / "url.otioz"
    write_timeline(tl, out, "otioz", Options(copy_media=True, jianying=True))
    with zipfile.ZipFile(out) as z:
        assert "media/A.mp4" in z.namelist()
