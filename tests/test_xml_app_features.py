"""XML 来源软件特性解析：变速 / 转场 / pproTicks / 链接组映射到 OTIO，映射不了的丢弃并记入报告。"""
import xml.etree.ElementTree as ET

import opentimelineio as otio

from otio_bridge.formats import read_timeline, write_timeline
from otio_bridge.formats.base import Options
from otio_bridge.formats.detect import detect_file

HEAD = '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="{v}">\n'
TAIL = "</xmeml>\n"


def _xmeml(version, body):
    return HEAD.format(v=version) + body + TAIL


PREMIERE_XML = _xmeml("4", """
 <sequence id="sequence-1">
  <name>Premiere Cut</name>
  <rate><timebase>25</timebase><ntsc>FALSE</ntsc></rate>
  <media><video><track>
   <clipitem id="clipitem-1">
    <name>A.mp4</name>
    <duration>250</duration>
    <rate><timebase>25</timebase><ntsc>FALSE</ntsc></rate>
    <start>0</start><end>50</end><in>0</in><out>100</out>
    <pproTicksIn>0</pproTicksIn>
    <pproTicksOut>1016064000000</pproTicksOut>
    <file id="file-1"><name>A.mp4</name><pathurl>file:///media/A.mp4</pathurl>
      <rate><timebase>25</timebase><ntsc>FALSE</ntsc></rate><duration>250</duration></file>
    <filter>
     <effect>
      <name>Time Remap</name><effectid>Time Remap</effectid>
      <effectcategory>motion</effectcategory><effecttype>motion</effecttype><mediatype>video</mediatype>
      <parameter><parameterid>speed</parameterid><name>Speed</name><value>200</value></parameter>
     </effect>
    </filter>
    <filter>
     <effect><name>Lumetri Color</name><effectid>AE.ADBE Lumetri</effectid></effect>
    </filter>
    <link><linkclipref>clipitem-1</linkclipref><mediatype>video</mediatype>
      <trackindex>1</trackindex><clipindex>1</clipindex><groupindex>1</groupindex></link>
   </clipitem>
  </track></video></media>
 </sequence>
""")

FCP7_XML = _xmeml("4", """
 <sequence id="sequence-1">
  <name>FCP7 Cut</name>
  <rate><timebase>25</timebase><ntsc>FALSE</ntsc></rate>
  <media><video><track>
   <clipitem id="clipitem-1">
    <name>slow.mp4</name>
    <rate><timebase>25</timebase><ntsc>FALSE</ntsc></rate>
    <start>0</start><end>100</end><in>0</in><out>50</out>
    <filter>
     <effect>
      <name>Timeremap</name><effectid>timeremap</effectid>
      <effectcategory>motion</effectcategory><effecttype>motion</effecttype><mediatype>video</mediatype>
      <parameter><parameterid>speed</parameterid><name>speed</name><value>50</value></parameter>
      <parameter><parameterid>reverse</parameterid><name>reverse</name><value>TRUE</value></parameter>
     </effect>
    </filter>
   </clipitem>
   <transitionitem>
    <start>90</start><end>110</end><alignment>center</alignment>
    <effect>
     <name>Cross Dissolve</name><effectid>Cross Dissolve</effectid>
     <effectcategory>Dissolve</effectcategory><effecttype>transition</effecttype><mediatype>video</mediatype>
    </effect>
   </transitionitem>
   <clipitem id="clipitem-2">
    <name>freeze.mp4</name>
    <rate><timebase>25</timebase><ntsc>FALSE</ntsc></rate>
    <start>100</start><end>200</end><in>0</in><out>100</out>
    <filter>
     <effect>
      <name>Timeremap</name><effectid>timeremap</effectid>
      <parameter><parameterid>speed</parameterid><name>speed</name><value>0</value></parameter>
     </effect>
    </filter>
   </clipitem>
  </track></video></media>
 </sequence>
""")

RESOLVE_XML = _xmeml("5", """
 <sequence id="sequence-1">
  <name>Resolve Cut</name>
  <comment>Exported from DaVinci Resolve</comment>
  <rate><timebase>25</timebase><ntsc>FALSE</ntsc></rate>
  <media><video><track>
   <clipitem id="clipitem-1">
    <name>fast.mp4</name>
    <rate><timebase>25</timebase><ntsc>FALSE</ntsc></rate>
    <start>0</start><end>40</end><in>0</in><out>60</out>
    <filter>
     <effect>
      <name>Speed</name><effectid>Speed</effectid>
      <parameter><parameterid>speed</parameterid><name>Speed</name><value>150</value></parameter>
     </effect>
    </filter>
   </clipitem>
  </track></video></media>
 </sequence>
""")

RATIO_XML = _xmeml("4", """
 <sequence id="sequence-1">
  <name>Ratio Cut</name>
  <rate><timebase>25</timebase><ntsc>FALSE</ntsc></rate>
  <media><video><track>
   <clipitem id="clipitem-1">
    <name>ramp.mp4</name>
    <rate><timebase>25</timebase><ntsc>FALSE</ntsc></rate>
    <start>0</start><end>40</end><in>0</in><out>120</out>
   </clipitem>
  </track></video></media>
 </sequence>
""")

VARIABLE_SPEED_XML = _xmeml("4", """
 <sequence id="sequence-1">
  <name>Var Cut</name>
  <rate><timebase>25</timebase><ntsc>FALSE</ntsc></rate>
  <media><video><track>
   <clipitem id="clipitem-1">
    <name>var.mp4</name>
    <rate><timebase>25</timebase><ntsc>FALSE</ntsc></rate>
    <start>0</start><end>50</end><in>0</in><out>50</out>
    <filter>
     <effect>
      <name>Timeremap</name><effectid>timeremap</effectid>
      <parameter>
       <parameterid>speed</parameterid><name>speed</name>
       <keyframe><when>0</when><value>100</value></keyframe>
       <keyframe><when>25</when><value>200</value></keyframe>
      </parameter>
     </effect>
    </filter>
   </clipitem>
  </track></video></media>
 </sequence>
""")


def _clips(tl):
    return [it for it in tl.tracks[0] if isinstance(it, otio.schema.Clip)]


def _speed_of(clip):
    for eff in clip.effects:
        if isinstance(eff, otio.schema.LinearTimeWarp):
            return float(eff.time_scalar)
        if isinstance(eff, otio.schema.FreezeFrame):
            return 0.0
    return None


# ---------------------------------------------------------------- Premiere

def test_premiere_speed_ticks_links_and_drop_report(tmp_path):
    p = tmp_path / "premiere.xml"
    p.write_text(PREMIERE_XML, encoding="utf-8")

    det = detect_file(p)
    assert det["app"] == "premiere"
    assert "Time Remap 变速" in det["optimizations"]

    tl = read_timeline(p)
    clip = _clips(tl)[0]
    assert _speed_of(clip) == 2.0
    assert clip.source_range.start_time.value == 0
    assert int(round(clip.source_range.duration.value)) == 50  # 时间线时长保持 50 帧
    sa = tl.metadata["source_app"]
    assert sa["app"] == "premiere"

    report = tl.metadata["otio_bridge"]["xmeml_import"]
    assert report["app"] == "premiere"
    assert report["mapped"]["speed"] == 1
    assert report["mapped"]["ppro_ticks"] == 1
    assert report["mapped"]["links"] == 1
    # 非变速滤镜不再丢弃：保留为 OTIO Effect + 原始 filter（写回 xmeml 时原样输出）
    assert report["dropped_count"] == 0
    assert report["mapped"]["filters"] == 1
    assert any(getattr(e, "name", "") == "Lumetri Color" for e in clip.effects)

    # Premiere 链接组保留在 OTIO metadata 里
    links = clip.metadata["xmeml"]["links"]
    assert links[0]["linkclipref"] == "clipitem-1"

    # 写回：按 Premiere 风格（Time Remap + pproTicks + link）
    out = tmp_path / "premiere_out.xml"
    write_timeline(tl, out, "xmeml")
    text = out.read_text(encoding="utf-8")
    assert "Time Remap" in text and "pproTicksIn" in text and "<link>" in text
    assert "Lumetri Color" in text          # 原始滤镜原样输出
    assert "version=\"4\"" in text

    back = read_timeline(out)
    assert _speed_of(_clips(back)[0]) == 2.0
    assert back.metadata["xmeml"]["app"] == "premiere"


# ---------------------------------------------------------------- FCP7

def test_fcp7_timeremap_reverse_freeze_and_transition(tmp_path):
    p = tmp_path / "fcp7.xml"
    p.write_text(FCP7_XML, encoding="utf-8")

    tl = read_timeline(p)
    track = tl.tracks[0]
    kinds = [type(it).__name__ for it in track]
    assert kinds == ["Clip", "Transition", "Clip"]

    c1, tr, c2 = list(track)
    assert _speed_of(c1) == 0.5
    eff = c1.effects[0]
    assert isinstance(eff, otio.schema.LinearTimeWarp)
    assert eff.metadata["otio_bridge"]["reverse"] is True
    assert _speed_of(c2) == 0.0
    assert isinstance(c2.effects[0], otio.schema.FreezeFrame)

    assert isinstance(tr, otio.schema.Transition)
    assert tr.transition_type == otio.schema.TransitionTypes.SMPTE_Dissolve
    assert tr.in_offset.value == 10 and tr.out_offset.value == 10
    assert int(round(tr.in_offset.value + tr.out_offset.value)) == 20

    report = tl.metadata["otio_bridge"]["xmeml_import"]
    assert report["app"] == "fcp7"
    assert report["mapped"]["speed"] == 1
    assert report["mapped"]["freeze"] == 1
    assert report["mapped"]["transitions"] == 1
    assert report["dropped_count"] == 0

    out = tmp_path / "fcp7_out.xml"
    write_timeline(tl, out, "xmeml")
    text = out.read_text(encoding="utf-8")
    assert "<transitionitem>" in text and "Cross Dissolve" in text
    assert "Timeremap" in text and "<value>50</value>" in text and "<value>0</value>" in text
    assert "<value>TRUE</value>" in text

    back = read_timeline(out)
    bk = [type(it).__name__ for it in back.tracks[0]]
    assert bk == ["Clip", "Transition", "Clip"]
    bc1, btr, bc2 = list(back.tracks[0])
    assert _speed_of(bc1) == 0.5
    assert _speed_of(bc2) == 0.0
    assert btr.metadata["xmeml"]["effect_name"] == "Cross Dissolve"
    assert int(round(btr.in_offset.value)) == 10 and int(round(btr.out_offset.value)) == 10

    # 写出后 clip 的 in/out 应按变速换算：0..50（0.5x / 100 帧时间线）与 0..100（冻结帧）
    root = ET.parse(out).getroot()
    cis = root.findall(".//clipitem")
    assert cis[0].find("in").text == "0" and cis[0].find("out").text == "50"
    assert cis[1].find("in").text == "0" and cis[1].find("out").text == "100"


# ---------------------------------------------------------------- Resolve

def test_resolve_speed_and_comment(tmp_path):
    p = tmp_path / "resolve.xml"
    p.write_text(RESOLVE_XML, encoding="utf-8")

    det = detect_file(p)
    assert det["app"] == "resolve"

    tl = read_timeline(p)
    assert _speed_of(_clips(tl)[0]) == 1.5
    assert tl.metadata["xmeml"]["comment"] == "Exported from DaVinci Resolve"
    assert tl.metadata["source_app"]["app"] == "resolve"

    out = tmp_path / "resolve_out.xml"
    write_timeline(tl, out, "xmeml")
    text = out.read_text(encoding="utf-8")
    assert 'version="5"' in text
    assert "Exported from DaVinci Resolve" in text
    # 变速滤镜有原始数据（Resolve 的 Speed）：原样输出，不改写成 Timeremap
    assert "<name>Speed</name>" in text and "<value>150</value>" in text

    back = read_timeline(out)
    assert _speed_of(_clips(back)[0]) == 1.5


def test_xml_source_manual_override_controls_flavor(tmp_path):
    p = tmp_path / "premiere.xml"
    p.write_text(PREMIERE_XML, encoding="utf-8")

    # 自动：Premiere 风格
    auto = read_timeline(p)
    out_auto = tmp_path / "auto.xml"
    write_timeline(auto, out_auto, "xmeml")
    assert "Time Remap" in out_auto.read_text(encoding="utf-8")

    # 手动指定 fcp7：按 FCP7 解析（Time Remap 名字里含 time remap 仍能读变速），写回 fcp7 风格
    forced = read_timeline(p, None, Options(xml_source="fcp7"))
    assert forced.metadata["otio_bridge"]["xmeml_import"]["app"] == "fcp7"
    assert _speed_of(_clips(forced)[0]) == 2.0
    out_forced = tmp_path / "forced.xml"
    write_timeline(forced, out_forced, "xmeml", Options(xml_source="fcp7"))
    text = out_forced.read_text(encoding="utf-8")
    assert "Timeremap" in text and "Time Remap" not in text


# ---------------------------------------------------------------- 推断 / 曲线

def test_speed_inferred_from_in_out_ratio(tmp_path):
    p = tmp_path / "ratio.xml"
    p.write_text(RATIO_XML, encoding="utf-8")
    tl = read_timeline(p)
    clip = _clips(tl)[0]
    assert _speed_of(clip) == 3.0
    rep = tl.metadata["otio_bridge"]["xmeml_import"]
    assert rep["mapped"]["speed"] == 1
    assert clip.metadata["xmeml"]["speed_source"] == "in/out ratio"

    out = tmp_path / "ratio_out.xml"
    write_timeline(tl, out, "xmeml")
    root = ET.parse(out).getroot()
    ci = root.find(".//clipitem")
    assert ci.find("out").text == "120"  # 40 * 3
    assert "Timeremap" in out.read_text(encoding="utf-8")


def test_variable_speed_ramp_is_preserved_as_curve(tmp_path):
    """speed 参数带关键帧的变速曲线：保留为曲线效果（不产生常量变速），写回 xmeml 原样输出。"""
    from otio_bridge.otio_utils import effect_speed_curve

    p = tmp_path / "var.xml"
    p.write_text(VARIABLE_SPEED_XML, encoding="utf-8")
    tl = read_timeline(p)
    clip = _clips(tl)[0]
    assert _speed_of(clip) is None
    curves = [effect_speed_curve(e) for e in clip.effects]
    curves = [c for c in curves if c]
    assert len(curves) == 1
    rep = tl.metadata["otio_bridge"]["xmeml_import"]
    assert rep["mapped"]["speed_curve"] == 1
    assert rep["dropped_count"] == 0
    # 片段本身仍保留
    assert int(round(clip.source_range.duration.value)) == 50

    out = tmp_path / "var_out.xml"
    write_timeline(tl, out, "xmeml")
    text = out.read_text(encoding="utf-8")
    assert "<keyframe>" in text and "<when>25</when>" in text


# ---------------------------------------------------------------- FCPXML timeMap

FCPXML_TIMEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.9">
 <resources>
  <format id="r1" frameDuration="1/25s" width="1920" height="1080"/>
  <asset id="r2" name="A.mp4" start="0s" duration="20s" hasVideo="1" videoSources="1" format="r1">
   <media-rep kind="original-media" src="file:///media/A.mp4"/>
  </asset>
 </resources>
 <library><event name="e"><project name="Speed Test">
  <sequence format="r1" duration="5s" tcStart="0s" tcFormat="NDF">
   <spine>
    <asset-clip ref="r2" offset="0s" name="A.mp4" start="0s" duration="5s">
     <timeMap>
      <timept time="0s" value="0s" interp="linear"/>
      <timept time="5s" value="10s" interp="linear"/>
     </timeMap>
    </asset-clip>
   </spine>
  </sequence>
 </project></event></library>
</fcpxml>
"""


def test_fcpxml_timemap_roundtrip(tmp_path):
    p = tmp_path / "speed.fcpxml"
    p.write_text(FCPXML_TIMEMAP, encoding="utf-8")
    tl = read_timeline(p)
    clip = _clips(tl)[0]
    assert _speed_of(clip) == 2.0
    rep = tl.metadata["otio_bridge"]["fcpxml_import"]
    assert rep["mapped"]["speed"] == 1 and rep["dropped_count"] == 0

    out = tmp_path / "speed_out.fcpxml"
    write_timeline(tl, out, "fcpxml", Options(fcpxml_version="1.9"))
    text = out.read_text(encoding="utf-8")
    assert "<timeMap>" in text and "<timept" in text
    root = ET.parse(out).getroot()
    pts = root.findall(".//timept")
    assert len(pts) == 2
    assert pts[-1].get("value") == "10s"

    back = read_timeline(out)
    assert _speed_of(_clips(back)[0]) == 2.0


def test_fcpxml_variable_timemap_dropped(tmp_path):
    xml = FCPXML_TIMEMAP.replace(
        '<timept time="5s" value="10s" interp="linear"/>',
        '<timept time="2.5s" value="2.5s" interp="linear"/>\n'
        '      <timept time="5s" value="10s" interp="linear"/>',
    )
    p = tmp_path / "ramp.fcpxml"
    p.write_text(xml, encoding="utf-8")
    tl = read_timeline(p)
    assert _speed_of(_clips(tl)[0]) is None
    rep = tl.metadata["otio_bridge"]["fcpxml_import"]
    assert rep["dropped_count"] == 1 and rep["dropped"][0]["kind"] == "speed_ramp"
