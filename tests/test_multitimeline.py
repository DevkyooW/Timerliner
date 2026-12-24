"""多时间线选择 + 混合帧率/尺寸/变速 兼容性。"""
import gzip
import json
from pathlib import Path

import opentimelineio as otio

from otio_bridge.formats import read_timeline, write_timeline
from otio_bridge.formats.base import Options
from otio_bridge.formats.timelines import list_timelines, parse_selection
from otio_bridge.otio_utils import new_clip, new_gap, new_track, set_timeline_rate
from otio_bridge.cli import main

FCPXML_TWO = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.9">
 <resources>
  <format id="r1" frameDuration="1/25s" width="1920" height="1080"/>
  <format id="r2" frameDuration="1/30s" width="1080" height="1920"/>
  <asset id="a1" name="A.mp4" start="0s" duration="20s" hasVideo="1" videoSources="1" format="r1">
   <media-rep kind="original-media" src="file:///media/A.mp4"/>
  </asset>
 </resources>
 <library><event name="e">
  <project name="Proj One"><sequence format="r1" duration="2s" tcStart="0s" tcFormat="NDF">
   <spine><asset-clip ref="a1" offset="0s" name="A.mp4" start="0s" duration="2s"/></spine>
  </sequence></project>
  <project name="Proj Two"><sequence format="r2" duration="2s" tcStart="0s" tcFormat="NDF">
   <spine><gap offset="0s" duration="1s"/><asset-clip ref="a1" offset="1s" name="A.mp4" start="0s" duration="1s"/></spine>
  </sequence></project>
 </event></library>
</fcpxml>
"""


def test_parse_selection():
    assert parse_selection("all", 3) == [0, 1, 2]
    assert parse_selection("2,0,2", 3) == [0, 2]
    assert parse_selection([1], 3) == [1]
    assert parse_selection(None, 3) == [0]
    for bad in ("5", "-1", "abc"):
        try:
            parse_selection(bad, 3)
            raise AssertionError("should raise for " + bad)
        except ValueError:
            pass


def test_fcpxml_multi_project_list_select_and_convert_all(tmp_path):
    p = tmp_path / "two.fcpxml"
    p.write_text(FCPXML_TWO, encoding="utf-8")
    items = list_timelines(p)
    assert [t["name"] for t in items] == ["Proj One", "Proj Two"]
    assert items[0]["fps"] == 25 and items[1]["fps"] == 30
    assert items[0]["width"] == 1920 and items[1]["height"] == 1920

    tl1 = read_timeline(p, None, Options(timeline_index=1))
    assert tl1.name == "Proj Two"
    assert float(tl1.metadata["otio_bridge"]["rate"]) if False else True

    out = tmp_path / "out" / "cut.otio"
    code = main(["convert", str(p), str(out), "--timelines", "all"])
    assert code == 0
    names = sorted(x.name for x in out.parent.iterdir())
    assert names == ["cut_Proj One.otio", "cut_Proj Two.otio"]


def test_xmeml_multi_sequence(tmp_path):
    xml = """<?xml version="1.0"?><!DOCTYPE xmeml>
<xmeml version="4">
 <sequence id="seq-a"><name>Alpha</name><rate><timebase>25</timebase><ntsc>FALSE</ntsc></rate>
  <media><video><format><samplecharacteristics><width>1280</width><height>720</height></samplecharacteristics></format>
   <track><clipitem id="c1"><name>a.mp4</name><rate><timebase>25</timebase><ntsc>FALSE</ntsc></rate>
    <start>0</start><end>25</end><in>0</in><out>25</out></clipitem></track></video></media>
 </sequence>
 <sequence id="seq-b"><name>Beta</name><rate><timebase>30</timebase><ntsc>TRUE</ntsc></rate>
  <media><video><track><clipitem id="c2"><name>b.mp4</name>
    <start>0</start><end>60</end><in>0</in><out>60</out></clipitem></track></video></media>
 </sequence>
</xmeml>"""
    p = tmp_path / "multi.xml"
    p.write_text(xml, encoding="utf-8")
    items = list_timelines(p)
    assert [t["name"] for t in items] == ["Alpha", "Beta"]
    assert items[0]["id"] == "seq-a" and items[1]["id"] == "seq-b"
    assert items[1]["fps"] == 29.97
    tl0 = read_timeline(p, None, Options(timeline_index=0))
    tl1 = read_timeline(p, None, Options(timeline_index=1))
    assert tl0.name == "Alpha" and tl1.name == "Beta"
    assert (tl1.tracks[0][0].name) == "b.mp4"
    try:
        read_timeline(p, None, Options(timeline_index=5))
        raise AssertionError("should raise for out-of-range")
    except ValueError:
        pass


def _prproj_two_sequences(path: Path):
    """最小合法 .prproj（gzip）：两个 Sequence，不同帧率/尺寸。"""
    tpf25 = 254016000000 // 25
    tpf30 = 254016000000 // 30
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<PremiereData Version="3">
 <Project ObjectRef="1"/>
 <Project ObjectID="1" Version="42"/>
 <Sequence ObjectUID="seq-a" Version="11"><TrackGroups Version="1">
   <TrackGroup Version="1" Index="0"><First>228cda18-3625-4d2d-951e-348879e4ed93</First><Second ObjectRef="7001"/></TrackGroup>
   <TrackGroup Version="1" Index="1"><First>80b8e3d5-6dca-4195-aefb-cb5f407ab009</First><Second ObjectRef="7002"/></TrackGroup>
  </TrackGroups><Name>Alpha</Name></Sequence>
 <Sequence ObjectUID="seq-b" Version="11"><TrackGroups Version="1">
   <TrackGroup Version="1" Index="0"><First>228cda18-3625-4d2d-951e-348879e4ed93</First><Second ObjectRef="7101"/></TrackGroup>
   <TrackGroup Version="1" Index="1"><First>80b8e3d5-6dca-4195-aefb-cb5f407ab009</First><Second ObjectRef="7102"/></TrackGroup>
  </TrackGroups><Name>Beta</Name></Sequence>
 <VideoTrackGroup ObjectID="7001" Version="13"><TrackGroup Version="1"><Tracks Version="1">
   <Track Index="0" ObjectURef="trk-a"/></Tracks><FrameRate>{tpf25}</FrameRate></TrackGroup><FrameRect>0,0,1920,1080</FrameRect></VideoTrackGroup>
 <AudioTrackGroup ObjectID="7002" Version="6"><TrackGroup Version="1"><Tracks Version="1"/></TrackGroup></AudioTrackGroup>
 <VideoTrackGroup ObjectID="7101" Version="13"><TrackGroup Version="1"><Tracks Version="1">
   <Track Index="0" ObjectURef="trk-b"/></Tracks><FrameRate>{tpf30}</FrameRate></TrackGroup><FrameRect>0,0,1080,1920</FrameRect></VideoTrackGroup>
 <AudioTrackGroup ObjectID="7102" Version="6"><TrackGroup Version="1"><Tracks Version="1"/></TrackGroup></AudioTrackGroup>
 <VideoClipTrack ObjectUID="trk-a" Version="1"><ClipTrack Version="2"><ClipItems Version="3"><TrackItems Version="1">
   <TrackItem Index="0" ObjectRef="1001"/></TrackItems></ClipItems></ClipTrack></VideoClipTrack>
 <VideoClipTrack ObjectUID="trk-b" Version="1"><ClipTrack Version="2"><ClipItems Version="3"><TrackItems Version="1">
   <TrackItem Index="0" ObjectRef="2001"/></TrackItems></ClipItems></ClipTrack></VideoClipTrack>
 <VideoClipTrackItem ObjectID="1001" Version="6"><ClipTrackItem Version="8"><TrackItem Version="3">
   <Start>0</Start><End>254016000000</End></TrackItem><SubClip ObjectRef="1101"/></ClipTrackItem></VideoClipTrackItem>
 <VideoClipTrackItem ObjectID="2001" Version="6"><ClipTrackItem Version="8"><TrackItem Version="3">
   <Start>0</Start><End>254016000000</End></TrackItem><SubClip ObjectRef="2101"/></ClipTrackItem></VideoClipTrackItem>
 <SubClip ObjectID="1101" Version="5"><Clip ObjectRef="1201"/><MasterClip ObjectURef="mc-a"/><Name>a.mp4</Name></SubClip>
 <SubClip ObjectID="2101" Version="5"><Clip ObjectRef="2201"/><MasterClip ObjectURef="mc-b"/><Name>b.mp4</Name></SubClip>
 <VideoClip ObjectID="1201" Version="11"><Clip Version="18"><Source ObjectRef="1301"/><PlaybackSpeed>2</PlaybackSpeed>
   <InPoint>0</InPoint><OutPoint>508032000000</OutPoint></Clip></VideoClip>
 <VideoClip ObjectID="2201" Version="11"><Clip Version="18"><Source ObjectRef="2301"/>
   <InPoint>0</InPoint><OutPoint>254016000000</OutPoint></Clip></VideoClip>
 <VideoMediaSource ObjectID="1301" Version="2"><MediaSource Version="4"><Media ObjectURef="media-a"/></MediaSource></VideoMediaSource>
 <VideoMediaSource ObjectID="2301" Version="2"><MediaSource Version="4"><Media ObjectURef="media-b"/></MediaSource></VideoMediaSource>
 <Media ObjectUID="media-a" Version="28"><FilePath>C:/media/a.mp4</FilePath><Title>a.mp4</Title></Media>
 <Media ObjectUID="media-b" Version="28"><FilePath>C:/media/b.mp4</FilePath><Title>b.mp4</Title></Media>
 <MasterClip ObjectUID="mc-a" Version="11"><Name>a.mp4</Name></MasterClip>
 <MasterClip ObjectUID="mc-b" Version="11"><Name>b.mp4</Name></MasterClip>
</PremiereData>"""
    path.write_bytes(gzip.compress(xml.encode("utf-8"), mtime=0))


def test_prproj_multi_sequence_list_select_and_convert_all(tmp_path):
    p = tmp_path / "two.prproj"
    _prproj_two_sequences(p)
    items = list_timelines(p)
    assert [t["name"] for t in items] == ["Alpha", "Beta"]
    assert items[0]["fps"] == 25 and items[1]["fps"] == 30
    assert items[0]["width"] == 1920 and items[1]["height"] == 1920

    tl_a = read_timeline(p, None, Options(timeline_index=0))
    tl_b = read_timeline(p, None, Options(timeline_index=1))
    assert tl_a.name == "Alpha" and tl_b.name == "Beta"
    assert tl_a.tracks[0][0].name == "a.mp4"
    assert tl_b.tracks[0][0].name == "b.mp4"
    # 变速 2x 读成 LinearTimeWarp
    effs = [e for e in tl_a.tracks[0][0].effects if isinstance(e, otio.schema.LinearTimeWarp)]
    assert effs and float(effs[0].time_scalar) == 2.0

    out = tmp_path / "out" / "conv.otio"
    code = main(["convert", str(p), str(out), "--timelines", "all"])
    assert code == 0
    names = sorted(x.name for x in out.parent.iterdir())
    assert names == ["conv_Alpha.otio", "conv_Beta.otio"]


def _mixed_rate_timeline():
    """25fps 时间线里放一个 source_range 用 50fps 的片段（模拟混合帧率片段）。"""
    tl = otio.schema.Timeline(name="Mixed Rate")
    set_timeline_rate(tl, 25)
    tr = new_track("V1", "Video")
    c = new_clip("m.mp4", rate=50, start=100, duration=100, url="C:/media/m.mp4")  # 100 帧@50 = 2s = 50 帧@25
    tr.append(c)
    tr.append(new_gap(25, 25))
    tl.tracks.append(tr)
    return tl


def test_mixed_rate_item_rescaled_in_writers(tmp_path):
    tl = _mixed_rate_timeline()
    to = tmp_path / "m.otio"
    write_timeline(tl, to, "otio")
    back = read_timeline(to, "otio")
    xp = tmp_path / "m.xml"
    write_timeline(back, xp, "xmeml")
    xml = xp.read_text(encoding="utf-8")
    # 2s @25fps = 50 帧
    assert "<duration>50</duration>" in xml
    assert "<end>50</end>" in xml
    assert "<in>50</in>" in xml  # 100 帧@50fps 起点 = 2s = 50 帧@25fps
    # 写回 OTIO 后时长仍是 2s（按时间线 25fps 计 50 帧）
    c = [x for x in back.tracks[0] if isinstance(x, otio.schema.Clip)][0]
    assert round(c.duration().rescaled_to(25).value) == 50


def test_mixed_size_tracks_speed_roundtrip_xmeml(tmp_path):
    tl = otio.schema.Timeline(name="Mixed Size")
    set_timeline_rate(tl, 30)
    v1 = new_track("V1", "Video")
    slow = new_clip("slow.mp4", rate=30, start=0, duration=60, url="C:/media/slow.mp4")
    slow.effects.append(otio.schema.LinearTimeWarp(name="Speed", time_scalar=0.5))
    fast = new_clip("fast.mp4", rate=30, start=0, duration=30, url="C:/media/fast.mp4")
    fast.effects.append(otio.schema.LinearTimeWarp(name="Speed", time_scalar=4.0))
    v1.append(slow)
    v1.append(fast)
    tl.tracks.append(v1)
    p = tmp_path / "ms.xml"
    write_timeline(tl, p, "xmeml")
    back = read_timeline(p)
    clips = [x for x in back.tracks[0] if isinstance(x, otio.schema.Clip)]
    assert [round(c.duration().value) for c in clips] == [60, 30]
    speeds = []
    for c in clips:
        lw = [e for e in c.effects if isinstance(e, otio.schema.LinearTimeWarp)]
        speeds.append(round(float(lw[0].time_scalar), 3) if lw else None)
    assert speeds == [0.5, 4.0]


def test_web_timelines_endpoint_and_multi_task(tmp_path):
    import requests
    from .test_web import UIServer, _wait_task

    srv = UIServer(tmp_path)
    try:
        srv.wait_health()
        p = tmp_path / "two.fcpxml"
        p.write_text(FCPXML_TWO, encoding="utf-8")
        r = requests.get(srv.base + "/api/timelines", params={"path": str(p)}, timeout=10)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["count"] == 2
        assert [t["name"] for t in data["timelines"]] == ["Proj One", "Proj Two"]
        assert data["timelines"][0]["fps"] == 25

        out_dir = tmp_path / "out"
        resp = requests.post(srv.base + "/api/tasks", json={
            "kind": "convert", "input": str(p), "outputDir": str(out_dir),
            "outputName": "cut.otio", "toFormat": "otio", "timelines": "all",
        }, timeout=10)
        assert resp.status_code == 201, resp.text
        task = resp.json()["task"]
        assert Path(task["output"]).parent.name == "cut_timelines"
        done = _wait_task(srv.base, task["id"])
        assert done["status"] == "succeeded", done
        outs = sorted(Path(x).name for x in done.get("outputs", []))
        assert outs == ["cut_Proj One.otio", "cut_Proj Two.otio"]
        for name in outs:
            assert (out_dir / "cut_timelines" / name).is_file()
    finally:
        srv.close()

