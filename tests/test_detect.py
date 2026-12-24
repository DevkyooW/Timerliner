"""XML 来源软件识别 + xml_source 手动选择。"""
from pathlib import Path

import pytest

from otio_bridge.formats import read_timeline, write_timeline
from otio_bridge.formats.base import Options
from otio_bridge.formats.detect import detect_file, detect_xml_text

from .sample import make_sample_timeline

XMEML_HEAD = '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="{v}">\n'
XMEML_TAIL = "</xmeml>\n"

PREMIERE_XML = XMEML_HEAD.format(v="4") + """
 <sequence id="sequence-1">
  <name>Premiere Cut</name>
  <rate><timebase>25</timebase><ntsc>FALSE</ntsc></rate>
  <media><video><track>
   <clipitem id="clipitem-1">
    <name>a.mp4</name><start>0</start><end>50</end><in>25</in><out>75</out>
    <pproTicksIn>254016000000</pproTicksIn>
    <link><linkclipref>clipitem-1</linkclipref></link>
   </clipitem>
  </track></video></media>
 </sequence>
""" + XMEML_TAIL

RESOLVE_XML = XMEML_HEAD.format(v="5") + """
 <sequence id="sequence-1">
  <name>Resolve Cut</name>
  <comment>Exported from DaVinci Resolve</comment>
  <rate><timebase>25</timebase><ntsc>FALSE</ntsc></rate>
  <media><video><track>
   <clipitem id="clipitem-1">
    <name>a.mp4</name><start>0</start><end>50</end><in>0</in><out>50</out>
   </clipitem>
  </track></video></media>
 </sequence>
""" + XMEML_TAIL

GENERIC_V4 = XMEML_HEAD.format(v="4") + """
 <sequence id="sequence-1">
  <name>Plain</name>
  <rate><timebase>25</timebase><ntsc>FALSE</ntsc></rate>
  <media><video><track>
   <clipitem id="clipitem-1">
    <name>a.mp4</name><start>0</start><end>50</end><in>0</in><out>50</out>
   </clipitem>
  </track></video></media>
 </sequence>
""" + XMEML_TAIL


def test_detect_premiere():
    d = detect_xml_text(PREMIERE_XML)
    assert d["app"] == "premiere" and d["confidence"] == "high"
    assert d["xml_kind"] == "xmeml" and d["version"] == "4"
    assert any("pproTicks" in s for s in d["signals"])


def test_detect_resolve():
    d = detect_xml_text(RESOLVE_XML)
    assert d["app"] == "resolve" and d["confidence"] == "high"
    assert any("DaVinci Resolve" in s for s in d["signals"])


def test_detect_generic_is_low_confidence():
    d = detect_xml_text(GENERIC_V4)
    assert d["app"] == "fcp7" and d["confidence"] == "low"


def test_detect_fcpxml_text():
    d = detect_xml_text('<?xml version="1.0"?><fcpxml version="1.9"><resources/></fcpxml>')
    assert d["app"] == "fcpx" and d["confidence"] == "high" and d["version"] == "1.9"


def test_detect_file_for_generated_formats(tmp_path):
    from otio_bridge.formats import jianying

    tl = make_sample_timeline()
    p_xml = tmp_path / "davinci.xml"
    write_timeline(tl, p_xml, "xmeml")
    p_fcp = tmp_path / "cut.fcpxml"
    write_timeline(tl, p_fcp, "fcpxml")
    p_drt = tmp_path / "t.drt"
    write_timeline(tl, p_drt, "drt")
    p_otioz = tmp_path / "t.otioz"
    write_timeline(tl, p_otioz, "otioz")

    assert detect_file(p_fcp)["app"] == "fcpx"
    assert detect_file(p_drt)["app"] == "resolve"
    assert detect_file(p_otioz)["app"] == "jianying"
    # 本工具写出的 xmeml 是通用 v4（无厂商特征）→ 低置信度
    d = detect_file(p_xml)
    assert d["format"] == "xmeml" and d["confidence"] == "low"


def test_xml_source_manual_override(tmp_path):
    # 把 Premiere XML 强制当作 FCP7（xmeml）解析，metadata 记录用户指定
    p = tmp_path / "premiere.xml"
    p.write_text(PREMIERE_XML, encoding="utf-8")

    auto = read_timeline(p)
    assert auto.metadata["source_app"]["app"] == "premiere"
    assert auto.metadata["source_app"]["confidence"] == "high"
    assert auto.metadata["source_app"]["selected"] == "auto"

    forced = read_timeline(p, None, Options(xml_source="fcp7"))
    sa = forced.metadata["source_app"]
    assert sa["app"] == "fcp7" and sa["label"] == "Final Cut Pro 7"
    assert sa["confidence"] == "user" and sa["selected"] == "fcp7"
    assert "用户指定" in list(sa["signals"])

    # 用户以为它是 FCPXML：按 FCPXML 解析失败（显式选择真的会改变解析器）
    with pytest.raises(ValueError):
        read_timeline(p, None, Options(xml_source="fcpx"))
