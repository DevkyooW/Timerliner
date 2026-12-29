"""Regression tests for real DaVinci Resolve 21 exports and archive media carry-over."""
from __future__ import annotations

import json
import struct
import zipfile
from pathlib import Path

from timerliner.formats import read_timeline, write_timeline
from timerliner.formats.base import Options
from timerliner.otio_utils import new_clip, new_track, set_timeline_rate
import opentimelineio as otio


def _double_hex(val: float) -> str:
    return struct.pack("<d", float(val)).hex() + "0" * 16


def test_resolve_drt_uses_sequence_fps_and_global_start_time(tmp_path):
    """DRT/DRP should read sequence FPS from MpFolder.xml and store 01:00:00:00 in global_start_time."""
    drt = tmp_path / "TL1.drt"
    mp_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Sm2MpFolder>
  <Sm2Timeline DbId="tl-1">
    <Name>TL1_1080p25</Name>
    <Sequence>
      <Sm2Sequence DbId="seq-1">
        <FrameRate>{_double_hex(25.0)}</FrameRate>
      </Sm2Sequence>
    </Sequence>
  </Sm2Timeline>
</Sm2MpFolder>"""
    seq_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Sm2SequenceContainer DbId="cont-1">
  <VideoTrackVec>
    <Element>
      <Sm2TiTrack DbId="t1">
        <Sequence>seq-1</Sequence>
        <Items>
          <Element>
            <Sm2TiVideoClip DbId="c1">
              <Name>clip_24.mp4</Name>
              <Start>90000</Start>
              <Duration>100</Duration>
              <MediaStartTime>0</MediaStartTime>
              <MediaFilePath>/tmp/clip_24.mp4</MediaFilePath>
              <MediaFrameRate>{_double_hex(24.0)}</MediaFrameRate>
            </Sm2TiVideoClip>
          </Element>
        </Items>
      </Sm2TiTrack>
    </Element>
  </VideoTrackVec>
  <AudioTrackVec/>
  <SubtitleTrackVec/>
</Sm2SequenceContainer>"""
    with zipfile.ZipFile(drt, "w") as z:
        z.writestr("MediaPool/Master/MpFolder.xml", mp_xml)
        z.writestr("SeqContainer/seq-1.xml", seq_xml)

    tl = read_timeline(drt, "drt")
    assert tl.global_start_time == otio.opentime.RationalTime(90000, 25)
    assert abs(tl.duration().to_seconds() - 4.0) < 1e-6


def test_fcpxml_respects_tcstart_and_positive_lane_audio(tmp_path):
    """FCPXML should shift tcStart into global_start_time and route audio-only positive lanes to Audio tracks."""
    bundle = tmp_path / "TL1.fcpxml"
    bundle.mkdir()
    (bundle / "Info.fcpxml").write_text("""<?xml version="1.0" encoding="UTF-8"?>
<fcpxml version="1.10">
  <resources>
    <format id="r0" frameDuration="1/25s" width="1920" height="1080"/>
    <asset id="r1" name="v.mp4" format="r0" start="0/1s" duration="4/1s" hasVideo="1">
      <media-rep kind="original-media" src="file:///tmp/v.mp4"/>
    </asset>
    <asset id="r2" name="bgm.wav" start="0/1s" duration="6/1s" hasAudio="1" audioChannels="2" audioSources="1">
      <media-rep kind="original-media" src="file:///tmp/bgm.wav"/>
    </asset>
  </resources>
  <library>
    <event name="E">
      <project name="P">
        <sequence tcStart="3600/1s" format="r0" duration="10/1s">
          <spine>
            <asset-clip ref="r1" name="v.mp4" offset="3600/1s" start="0/1s" duration="4/1s"/>
            <gap name="Gap" offset="3604/1s" start="3600/1s" duration="6/1s">
              <asset-clip ref="r2" lane="1" name="bgm.wav" offset="3600/1s" start="0/1s" duration="6/1s"/>
            </gap>
          </spine>
        </sequence>
      </project>
    </event>
  </library>
</fcpxml>""", encoding="utf-8")

    tl = read_timeline(bundle, "fcpxml")
    assert tl.global_start_time == otio.opentime.RationalTime(90000, 25)
    assert len(list(tl.video_tracks())) == 1
    assert len(list(tl.audio_tracks())) == 1
    assert abs(tl.duration().to_seconds() - 10.0) < 1e-6


def test_otioz_and_jypack_carry_over_embedded_media(tmp_path):
    """Writing OTIOZ from OTIOZ or JYPACK with copy_media=True should preserve embedded media entries."""
    media = tmp_path / "demo.mp4"
    media.write_bytes(b"fake-video-bytes" * 32)

    tl = otio.schema.Timeline(name="Demo")
    set_timeline_rate(tl, 25.0)
    v1 = new_track("V1", otio.schema.TrackKind.Video)
    v1.append(new_clip("demo.mp4", rate=25.0, start=0, duration=50, url=str(media), media_kind="video"))
    tl.tracks.append(v1)

    otioz1 = tmp_path / "src.otioz"
    write_timeline(tl, otioz1, "otioz", Options(copy_media=True, jianying=True))
    # Remove disk file to ensure carry-over reads from source archive
    media_bytes = media.read_bytes()
    media.unlink()

    otioz2 = tmp_path / "dst_from_otioz.otioz"
    tl_in = read_timeline(otioz1, "otioz")
    write_timeline(tl_in, otioz2, "otioz", Options(copy_media=True, jianying=True))
    with zipfile.ZipFile(otioz2) as z:
        assert [n for n in z.namelist() if n.startswith("media/")] == ["media/demo.mp4"]
        assert z.read("media/demo.mp4") == media_bytes

    # JYPACK -> OTIOZ
    jypack = tmp_path / "src.jypack"
    draft = {
        "name": "JY",
        "fps": 25.0,
        "duration": 2_000_000,
        "canvas_config": {"width": 1920, "height": 1080},
        "materials": {
            "videos": [{"id": "v1", "type": "video", "material_name": "demo.mp4",
                        "path": "media/demo.mp4", "duration": 2_000_000, "width": 1920, "height": 1080}],
            "audios": [], "texts": [],
        },
        "tracks": [{
            "id": "t1", "type": "video", "name": "V1",
            "segments": [{"id": "s1", "material_id": "v1",
                          "source_timerange": {"start": 0, "duration": 2_000_000},
                          "target_timerange": {"start": 0, "duration": 2_000_000},
                          "speed": 1.0, "volume": 1.0}],
        }],
    }
    with zipfile.ZipFile(jypack, "w") as z:
        z.writestr("draft/JY/draft_info.json", json.dumps(draft))
        z.writestr("media/demo.mp4", media_bytes)

    otioz3 = tmp_path / "dst_from_jypack.otioz"
    tl_jy = read_timeline(jypack, "jypack")
    write_timeline(tl_jy, otioz3, "otioz", Options(copy_media=True, jianying=True))
    with zipfile.ZipFile(otioz3) as z:
        assert [n for n in z.namelist() if n.startswith("media/")] == ["media/demo.mp4"]
        assert z.read("media/demo.mp4") == media_bytes
