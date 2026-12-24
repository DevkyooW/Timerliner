import json
import zipfile
from pathlib import Path

from timerliner.formats import read_timeline, write_timeline
from timerliner.formats.base import Options
from timerliner.otio_utils import timeline_rate

MINIMAL = {
    "OTIO_SCHEMA": "Timeline.1",
    "name": "最小 OTIOZ 示例",
    "metadata": {"jianying": {"canvas": {"ratio": "16:9", "width": 1920, "height": 1080}}},
    "tracks": {
        "OTIO_SCHEMA": "Stack.1",
        "children": [
            {
                "OTIO_SCHEMA": "Track.1", "kind": "Video",
                "children": [{
                    "OTIO_SCHEMA": "Clip.1",
                    "source_range": {
                        "OTIO_SCHEMA": "TimeRange.1",
                        "start_time": {"OTIO_SCHEMA": "RationalTime.1", "value": 0, "rate": 30},
                        "duration": {"OTIO_SCHEMA": "RationalTime.1", "value": 150, "rate": 30},
                    },
                    "media_reference": {
                        "OTIO_SCHEMA": "ExternalReference.1",
                        "target_url": "media/still.png",
                        "metadata": {"jianying": {"material_id": "11111111-1111-1111-1111-111111111111"}},
                    },
                }],
            },
            {
                "OTIO_SCHEMA": "Track.1", "kind": "Video",
                "children": [{
                    "OTIO_SCHEMA": "Clip.1",
                    "source_range": {
                        "OTIO_SCHEMA": "TimeRange.1",
                        "start_time": {"OTIO_SCHEMA": "RationalTime.1", "value": 0, "rate": 30},
                        "duration": {"OTIO_SCHEMA": "RationalTime.1", "value": 150, "rate": 30},
                    },
                    "media_reference": {
                        "OTIO_SCHEMA": "MissingReference.1",
                        "metadata": {"jianying": {
                            "material_id": "22222222-2222-2222-2222-222222222222",
                            "text": "我的第一个 OTIOZ 工程", "font_size": 8, "alignment": "center",
                        }},
                    },
                }],
            },
        ],
    },
}


def test_read_jianying_minimal_otioz(tmp_path):
    p = tmp_path / "minimal.otioz"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("content.otio", json.dumps(MINIMAL, ensure_ascii=False, indent=2))
        z.writestr("media/still.png", b"\x89PNG\r\n\x1a\n")
    tl = read_timeline(p, "otioz")
    assert tl.name == "最小 OTIOZ 示例"
    assert float(timeline_rate(tl)) == 30.0
    assert len(tl.tracks) == 2
    c1 = tl.tracks[0][0]
    c2 = tl.tracks[1][0]
    assert c1.media_reference.target_url == "media/still.png"
    assert c1.media_reference.metadata["jianying"]["material_id"].startswith("1111")
    assert c2.name == "" and c2.source_range.duration.value == 150
    assert c2.media_reference.metadata["jianying"]["text"] == "我的第一个 OTIOZ 工程"
    assert tl.metadata["jianying"]["canvas"]["ratio"] == "16:9"


def test_otioz_write_copy_media_and_jianying_metadata(tmp_path):
    from .sample import make_sample_timeline

    tl = make_sample_timeline()
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    for name in ("A.mp4", "B.mp4", "title.png", "music.wav"):
        (media_dir / name).write_bytes(b"x")

    out = tmp_path / "packed.otioz"
    write_timeline(tl, out, "otioz", Options(copy_media=True, base_dir=str(tmp_path)))

    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert "content.otio" in names
        for name in ("media/A.mp4", "media/B.mp4", "media/title.png", "media/music.wav"):
            assert name in names
        doc = json.loads(z.read("content.otio"))

    assert doc["OTIO_SCHEMA"] == "Timeline.1"
    assert doc["metadata"]["jianying"]["canvas"]["ratio"] == "16:9"
    clip = doc["tracks"]["children"][0]["children"][0]
    refs = clip.get("media_references") or {"DEFAULT_MEDIA": clip.get("media_reference")}
    any_ref = next(iter(refs.values()))
    assert any_ref["target_url"].startswith("media/")
    assert any_ref["metadata"]["jianying"]["material_id"]


def test_otioz_strips_color_field_for_jianying(tmp_path):
    """剪映导入报「不支持color」：写 .otioz 时移除 OTIO 0.18 的 color 字段。"""
    from .sample import make_sample_timeline

    tl = make_sample_timeline()
    out = tmp_path / "clean.otioz"
    write_timeline(tl, out, "otioz", Options(jianying=True))

    with zipfile.ZipFile(out) as z:
        text = z.read("content.otio").decode("utf-8")
        doc = json.loads(text)

    def has_color(o):
        if isinstance(o, dict):
            if "color" in o:
                return True
            return any(has_color(v) for v in o.values())
        if isinstance(o, list):
            return any(has_color(v) for v in o)
        return False

    assert '"color"' not in text
    assert not has_color(doc)
    # 其余标准字段保留
    assert doc["tracks"]["OTIO_SCHEMA"] == "Stack.1"
    assert doc["metadata"]["jianying"]["canvas"]["ratio"] == "16:9"

    # 写出的 OTIOZ 仍可被本工具读回
    tl2 = read_timeline(out, "otioz")
    assert len(tl2.tracks) == len(tl.tracks)

    # 普通 .otio 保持标准 OTIO（不裁剪字段）
    plain = tmp_path / "plain.otio"
    write_timeline(tl, plain, "otio")
    assert '"color"' in plain.read_text(encoding="utf-8")


def test_otioz_drops_foreign_transitions_for_jianying(tmp_path):
    """剪映 12.1 导入未带 metadata.jianying 的 Transition.1 会报「草稿数据校验失败」。

    来自 xmeml/FCPXML 的转场无法可靠映射到剪映原生转场，写 .otioz 时丢弃并记录；
    转场不占时间线时长，两个片段保持首尾相接。
    """
    import opentimelineio as otio
    from timerliner.otio_utils import new_clip, new_track, set_timeline_rate

    tl = otio.schema.Timeline(name="转场测试")
    set_timeline_rate(tl, 24)
    v = new_track("V1", "Video")
    c1 = new_clip("A.mp4", rate=24, start=0, duration=48, url="media/A.mp4")
    c2 = new_clip("B.mp4", rate=24, start=0, duration=48, url="media/B.mp4")
    tr = otio.schema.Transition(
        name="Cross Dissolve",
        transition_type=otio.schema.TransitionTypes.SMPTE_Dissolve,
        in_offset=otio.opentime.RationalTime(12, 24),
        out_offset=otio.opentime.RationalTime(12, 24),
    )
    tr.metadata["xmeml"] = {"effect_name": "Cross Dissolve"}
    v.append(c1)
    v.append(tr)
    v.append(c2)
    tl.tracks.append(v)

    out = tmp_path / "drop_transition.otioz"
    write_timeline(tl, out, "otioz", Options(jianying=True))

    with zipfile.ZipFile(out) as z:
        text = z.read("content.otio").decode("utf-8")
        doc = json.loads(text)
        assert "version.txt" in z.namelist()

    assert "Transition.1" not in text
    kids = doc["tracks"]["children"][0]["children"]
    assert [k["OTIO_SCHEMA"] for k in kids] == ["Clip.2", "Clip.2"]
    dropped = doc["metadata"]["otio_bridge"]["otioz_dropped_transitions"]
    assert dropped[0]["name"] == "Cross Dissolve"
    assert dropped[0]["transition_type"] == "SMPTE_Dissolve"
    assert dropped[0]["in_offset"]["value"] == 12
    # 时间线时长不变（24+24 帧）
    tl2 = read_timeline(out, "otioz")
    assert tl2.tracks[0].duration().value == 96


def test_otioz_keeps_native_jianying_transition(tmp_path):
    """剪映自己导出的转场（带 metadata.jianying）在合法时保留，偏移不对则丢弃。"""
    import opentimelineio as otio
    from timerliner.otio_utils import new_clip, new_track, set_timeline_rate

    tl = otio.schema.Timeline(name="原生转场")
    set_timeline_rate(tl, 24)
    v = new_track("V1", "Video")
    c1 = new_clip("A.mp4", rate=24, start=0, duration=48, url="media/A.mp4")
    c2 = new_clip("B.mp4", rate=24, start=0, duration=48, url="media/B.mp4")
    tr = otio.schema.Transition(
        name="叠化",
        transition_type=otio.schema.TransitionTypes.SMPTE_Dissolve,
        in_offset=otio.opentime.RationalTime(12, 24),
        out_offset=otio.opentime.RationalTime(12, 24),
    )
    tr.metadata["jianying"] = {"resource": {
        "resource_id": "7000000000000000001", "effect_id": "7000000000000000002",
        "panel_id": "transition", "source_platform": 1,
    }}
    v.append(c1)
    v.append(tr)
    v.append(c2)
    tl.tracks.append(v)

    out = tmp_path / "native_transition.otioz"
    write_timeline(tl, out, "otioz", Options(jianying=True))
    with zipfile.ZipFile(out) as z:
        doc = json.loads(z.read("content.otio"))
    kids = doc["tracks"]["children"][0]["children"]
    assert [k["OTIO_SCHEMA"] for k in kids] == ["Clip.2", "Transition.1", "Clip.2"]
    res = kids[1]["metadata"]["jianying"]["resource"]
    assert res["resource_id"] == "7000000000000000001"
    assert res["effect_id"] == "7000000000000000002"
    assert "otioz_dropped_transitions" not in doc.get("metadata", {}).get("otio_bridge", {})

    # 只有 metadata.jianying 但没有 resource（协议必填）：丢弃
    tl3 = otio.schema.Timeline(name="缺 resource")
    set_timeline_rate(tl3, 24)
    v3 = new_track("V1", "Video")
    v3.append(new_clip("A.mp4", rate=24, start=0, duration=48, url="media/A.mp4"))
    nores = otio.schema.Transition(
        name="叠化",
        transition_type=otio.schema.TransitionTypes.SMPTE_Dissolve,
        in_offset=otio.opentime.RationalTime(12, 24),
        out_offset=otio.opentime.RationalTime(12, 24),
    )
    nores.metadata["jianying"] = {"material_id": "11111111-1111-4111-8111-111111111111"}
    v3.append(nores)
    v3.append(new_clip("B.mp4", rate=24, start=0, duration=48, url="media/B.mp4"))
    tl3.tracks.append(v3)
    out3 = tmp_path / "no_resource.otioz"
    write_timeline(tl3, out3, "otioz", Options(jianying=True))
    with zipfile.ZipFile(out3) as z:
        text3 = z.read("content.otio").decode("utf-8")
    assert "Transition.1" not in text3
    assert "otioz_dropped_transitions" in text3

    # 不对称偏移：丢弃
    tl2 = otio.schema.Timeline(name="不对称转场")
    set_timeline_rate(tl2, 24)
    v2 = new_track("V1", "Video")
    v2.append(new_clip("A.mp4", rate=24, start=0, duration=48, url="media/A.mp4"))
    bad = otio.schema.Transition(
        name="叠化",
        transition_type=otio.schema.TransitionTypes.SMPTE_Dissolve,
        in_offset=otio.opentime.RationalTime(12, 24),
        out_offset=otio.opentime.RationalTime(6, 24),
    )
    bad.metadata["jianying"] = {"resource": {
        "resource_id": "7000000000000000001", "effect_id": "7000000000000000002",
        "panel_id": "transition",
    }}
    v2.append(bad)
    v2.append(new_clip("B.mp4", rate=24, start=0, duration=48, url="media/B.mp4"))
    tl2.tracks.append(v2)
    out2 = tmp_path / "bad_transition.otioz"
    write_timeline(tl2, out2, "otioz", Options(jianying=True))
    with zipfile.ZipFile(out2) as z:
        text2 = z.read("content.otio").decode("utf-8")
    assert "Transition.1" not in text2
    assert "otioz_dropped_transitions" in text2


def test_otioz_reuses_material_id_for_same_target(tmp_path):
    """同一 target_url 的多个 Clip 共用一个 material_id（协议：素材复用同一 material_id）。"""
    import opentimelineio as otio
    from timerliner.otio_utils import new_clip, new_track, set_timeline_rate

    tl = otio.schema.Timeline(name="素材复用")
    set_timeline_rate(tl, 25)
    v = new_track("V1", "Video")
    v.append(new_clip("A1", rate=25, start=0, duration=25, url="media/A.mp4"))
    v.append(new_clip("A2", rate=25, start=25, duration=25, url="media/A.mp4"))
    v.append(new_clip("B", rate=25, start=0, duration=25, url="media/B.mp4"))
    tl.tracks.append(v)

    out = tmp_path / "reuse.otioz"
    write_timeline(tl, out, "otioz", Options(jianying=True))
    with zipfile.ZipFile(out) as z:
        doc = json.loads(z.read("content.otio"))
    refs = []
    for clip in doc["tracks"]["children"][0]["children"]:
        ref = clip["media_references"][clip["active_media_reference_key"]]
        refs.append((ref["target_url"], ref["metadata"]["jianying"]["material_id"]))
    assert refs[0][0] == refs[1][0] == "media/A.mp4"
    assert refs[0][1] == refs[1][1]
    assert refs[2][0] == "media/B.mp4" and refs[2][1] != refs[0][1]


def test_otioz_drops_effects_for_jianying(tmp_path):
    """剪映导入报「不支持effects」：写 .otioz 时移除 effects 字段并把丢弃的变速记到 metadata。"""
    import opentimelineio as otio
    from timerliner.otio_utils import new_clip, new_track, set_timeline_rate

    tl = otio.schema.Timeline(name="变速测试")
    set_timeline_rate(tl, 25)
    v = new_track("V1", "Video")
    clip = new_clip("A.mp4", rate=25, start=0, duration=100, url="media/A.mp4")
    eff = otio.schema.LinearTimeWarp(name="Speed", time_scalar=2.0)
    eff.metadata["otio_bridge"] = {"speed": 2.0, "source": "xmeml"}
    clip.effects.append(eff)
    v.append(clip)
    tl.tracks.append(v)

    # 普通 .otio 仍带 effects（标准 OTIO 不裁剪）
    plain = tmp_path / "plain.otio"
    write_timeline(tl, plain, "otio")
    assert '"effects": [' in plain.read_text(encoding="utf-8")

    out = tmp_path / "no_effects.otioz"
    write_timeline(tl, out, "otioz", Options(jianying=True))
    with zipfile.ZipFile(out) as z:
        text = z.read("content.otio").decode("utf-8")
        doc = json.loads(text)

    def has_key(o, key):
        if isinstance(o, dict):
            return key in o or any(has_key(v, key) for v in o.values())
        if isinstance(o, list):
            return any(has_key(v, key) for v in o)
        return False

    assert not has_key(doc, "effects")
    assert "otioz_dropped_effects" in text
    clip_json = doc["tracks"]["children"][0]["children"][0]
    dropped = clip_json["metadata"]["otio_bridge"]["otioz_dropped_effects"]
    assert dropped[0]["schema"] == "LinearTimeWarp.1"
    assert dropped[0]["time_scalar"] == 2.0
    # 常量变速转写到协议字段 metadata.jianying.speed（协议 5.2.2）
    assert clip_json["metadata"]["jianying"]["speed"] == 2
    assert clip_json["metadata"]["otio_bridge"]["otioz_mapped_speed"] == 2
    assert dropped[0]["mapped_to"] == "metadata.jianying.speed"
    # 协议 4.4：source_range.duration 是变速前源长度 = 100 帧 × 2 = 200 帧（播放仍 100 帧）
    assert clip_json["source_range"]["duration"]["value"] == 200.0
    # 读回后还原成本工具约定：duration = 播放时长 100，变速用 LinearTimeWarp
    tl2 = read_timeline(out, "otioz")
    c2 = tl2.tracks[0][0]
    assert c2.source_range.duration.value == 100.0
    assert isinstance(c2.effects[0], otio.schema.LinearTimeWarp)
    assert c2.effects[0].time_scalar == 2.0
    # 再写一次仍稳定（duration 再次 ×2）
    out2 = tmp_path / "no_effects2.otioz"
    write_timeline(tl2, out2, "otioz", Options(jianying=True))
    with zipfile.ZipFile(out2) as z:
        doc2 = json.loads(z.read("content.otio"))
    c_json2 = doc2["tracks"]["children"][0]["children"][0]
    assert c_json2["source_range"]["duration"]["value"] == 200.0
    assert c_json2["metadata"]["jianying"]["speed"] == 2


def test_otioz_sanitizes_canvas_version_speed_and_markers(tmp_path):
    """按协议收敛枚举/格式：画布 ratio 枚举、version a.b.c、speed 0.1～100、Stack 标记不可用。"""
    import opentimelineio as otio
    from timerliner.otio_utils import new_clip, new_track, set_timeline_rate

    tl = otio.schema.Timeline(name="字段清洗")
    set_timeline_rate(tl, 25)
    tl.metadata["jianying"] = {
        "canvas": {"width": 2560, "height": 1350, "ratio": "256:135"},
        "version": "1.0",          # 不是 a.b.c，应被移除
    }
    v = new_track("V1", "Video")
    clip = new_clip("A.mp4", rate=25, start=0, duration=50, url="media/A.mp4")
    clip.metadata["jianying"] = {"speed": 500}   # 超出 0.1～100，应被移除
    clip.markers.append(otio.schema.Marker(
        name="镜头标记",
        marked_range=otio.opentime.TimeRange(
            otio.opentime.RationalTime(0, 25), otio.opentime.RationalTime(0, 25)),
    ))
    v.append(clip)
    tl.tracks.append(v)
    tl.tracks.markers.append(otio.schema.Marker(
        name="轨道标记",
        marked_range=otio.opentime.TimeRange(
            otio.opentime.RationalTime(0, 25), otio.opentime.RationalTime(0, 25)),
    ))

    out = tmp_path / "sanitize.otioz"
    write_timeline(tl, out, "otioz", Options(jianying=True))
    with zipfile.ZipFile(out) as z:
        doc = json.loads(z.read("content.otio"))

    jy = doc["metadata"]["jianying"]
    # 尺寸已知时省略非枚举 ratio（width/height 优先生效）
    assert "ratio" not in jy["canvas"]
    assert jy["canvas"]["width"] == 2560 and jy["canvas"]["height"] == 1350
    assert "version" not in jy

    # Stack/Track 不能带标记：丢弃并记录
    assert "markers" not in doc["tracks"]
    dropped = doc["metadata"]["otio_bridge"]["otioz_dropped_markers"]
    assert dropped[0]["schema"] == "Stack.1" and dropped[0]["count"] == 1

    clip_json = doc["tracks"]["children"][0]["children"][0]
    assert "speed" not in clip_json["metadata"]["jianying"]
    # Clip 标记保留为 Marker.2 且颜色为协议枚举
    mk = clip_json["markers"][0]
    assert mk["OTIO_SCHEMA"] == "Marker.2"
    assert mk["color"] == "RED"
    assert mk["name"] == "镜头标记"


def _all_rates(obj, out=None):
    out = [] if out is None else out
    if isinstance(obj, dict):
        if obj.get("OTIO_SCHEMA") == "RationalTime.1":
            out.append(obj.get("rate"))
        for v in obj.values():
            _all_rates(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _all_rates(v, out)
    return out


def test_otioz_conforms_mixed_rates_to_timeline_rate(tmp_path):
    """混合帧率时间线写 OTIOZ：所有 RationalTime 统一到时间线帧率，秒数不变。"""
    import opentimelineio as otio
    from timerliner.otio_utils import new_clip, new_gap, new_track, set_timeline_rate

    tl = otio.schema.Timeline(name="混合帧率")
    set_timeline_rate(tl, 25)
    v = new_track("V1", "Video")
    # 源 23.976：48 帧 = 2.002 秒 → 25 fps 下 50 帧
    v.append(new_clip("A.mp4", rate=24000 / 1001, start=24, duration=48, url="media/A.mp4"))
    v.append(new_gap(25, 25))
    # 源 30：90 帧 = 3 秒 → 25 fps 下 75 帧
    v.append(new_clip("B.mp4", rate=30, start=30, duration=90, url="media/B.mp4"))
    tl.tracks.append(v)

    out = tmp_path / "mixed.otioz"
    write_timeline(tl, out, "otioz", Options(jianying=True, copy_media=False))
    with zipfile.ZipFile(out) as z:
        doc = json.loads(z.read("content.otio"))

    rates = _all_rates(doc)
    assert rates and all(abs(float(r) - 25.0) < 1e-9 for r in rates)
    kids = doc["tracks"]["children"][0]["children"]
    assert kids[0]["source_range"]["duration"] == {"OTIO_SCHEMA": "RationalTime.1", "value": 50, "rate": 25}
    assert kids[0]["source_range"]["start_time"]["value"] == 25
    assert kids[2]["source_range"]["duration"]["value"] == 75
    assert doc["metadata"]["otio_bridge"]["rate"] == "25/1"
    info = doc["metadata"]["otio_bridge"]["otioz_timeline_rate"]
    assert info["fps"] == 25.0 and info["source"] == "timeline"
    assert info["rescaled_times"] > 0


def test_otioz_fps_option_overrides_timeline_rate(tmp_path):
    """显式 fps 覆盖时间线帧率：按目标帧率重算帧数，秒数保持不变。"""
    import opentimelineio as otio
    from timerliner.otio_utils import new_clip, new_gap, new_track, set_timeline_rate

    tl = otio.schema.Timeline(name="指定帧率")
    set_timeline_rate(tl, 25)
    v = new_track("V1", "Video")
    v.append(new_clip("A.mp4", rate=25, start=25, duration=50, url="media/A.mp4"))  # 2 秒
    v.append(new_gap(25, 25))                                                      # 1 秒
    v.append(new_clip("B.mp4", rate=25, start=0, duration=75, url="media/B.mp4"))  # 3 秒
    tl.tracks.append(v)

    out = tmp_path / "fps30.otioz"
    write_timeline(tl, out, "otioz", Options(jianying=True, fps=30))
    with zipfile.ZipFile(out) as z:
        doc = json.loads(z.read("content.otio"))

    rates = _all_rates(doc)
    assert rates and all(abs(float(r) - 30.0) < 1e-9 for r in rates)
    kids = doc["tracks"]["children"][0]["children"]
    assert kids[0]["source_range"]["duration"]["value"] == 60
    assert kids[0]["source_range"]["start_time"]["value"] == 30
    assert kids[1]["source_range"]["duration"]["value"] == 30
    assert kids[2]["source_range"]["duration"]["value"] == 90
    assert doc["metadata"]["otio_bridge"]["rate"] == "30/1"
    info = doc["metadata"]["otio_bridge"]["otioz_timeline_rate"]
    assert info["fps"] == 30.0 and info["source"] == "fps"

    # 再读回：秒数不漂移，时间线帧率是 30
    tl2 = read_timeline(out, "otioz")
    assert float(timeline_rate(tl2)) == 30.0
    assert tl2.tracks[0][0].source_range.duration.value == 60


def test_otioz_conforms_fractional_rate(tmp_path):
    """29.97 输出：rate 为 30000/1001 的浮点，帧数为整数。"""
    import opentimelineio as otio
    from timerliner.otio_utils import new_clip, new_track, set_timeline_rate

    tl = otio.schema.Timeline(name="29.97")
    set_timeline_rate(tl, 25)
    v = new_track("V1", "Video")
    v.append(new_clip("A.mp4", rate=25, start=0, duration=50, url="media/A.mp4"))   # 2 秒
    v.append(new_clip("B.mp4", rate=25, start=0, duration=30, url="media/B.mp4"))   # 1.2 秒
    tl.tracks.append(v)

    out = tmp_path / "ntsc.otioz"
    write_timeline(tl, out, "otioz", Options(jianying=True, fps=29.97))
    with zipfile.ZipFile(out) as z:
        doc = json.loads(z.read("content.otio"))
    kids = doc["tracks"]["children"][0]["children"]
    r = kids[0]["source_range"]["duration"]["rate"]
    assert abs(float(r) - 29.97) < 1e-9
    assert kids[0]["source_range"]["duration"]["value"] == 60      # 2s × 29.97 ≈ 59.94 → 60
    assert kids[1]["source_range"]["duration"]["value"] == 36      # 1.2s × 29.97 ≈ 35.96 → 36
    rates = _all_rates(doc)
    assert all(abs(float(x) - 29.97) < 1e-9 for x in rates)


def test_cli_xml_to_otioz_fps_is_output_rate_not_read_override(tmp_path):
    """30fps XML → OTIOZ --fps 25：按源 30fps 读出（3 秒），再在 25fps 下写 75 帧，秒数不变。"""
    import opentimelineio as otio
    from timerliner.cli import main
    from timerliner.otio_utils import new_clip, new_track, set_timeline_rate

    tl = otio.schema.Timeline(name="x30")
    set_timeline_rate(tl, 30)
    tr = new_track("V1", "Video")
    tr.append(new_clip("a.mp4", rate=30, start=0, duration=90, url="media/a.mp4"))  # 3 秒
    tl.tracks.append(tr)
    src = tmp_path / "in.xml"
    write_timeline(tl, src, "xmeml", Options())

    out = tmp_path / "out.otioz"
    assert main(["convert", str(src), str(out), "--to", "otioz", "--fps", "25", "--no-copy-media"]) == 0
    with zipfile.ZipFile(out) as z:
        doc = json.loads(z.read("content.otio"))
    sr = doc["tracks"]["children"][0]["children"][0]["source_range"]
    assert sr["duration"] == {"OTIO_SCHEMA": "RationalTime.1", "value": 75, "rate": 25}
    assert doc["metadata"]["otio_bridge"]["otioz_timeline_rate"]["source"] == "fps"


def test_standard_otioz_keeps_everything_and_official_bundle(tmp_path):
    """不勾选剪映优化：按 OTIOZ 官方公开标准应转尽转，完整保留标准字段、不注入剪映专属元数据。"""
    import opentimelineio as otio
    from timerliner.otio_utils import new_clip, new_gap, new_track, set_timeline_rate

    tl = otio.schema.Timeline(name="标准 OTIOZ")
    set_timeline_rate(tl, 25)
    tl.metadata["custom"] = {"project": "A"}
    v = new_track("V1", "Video")
    c1 = new_clip("A.mp4", rate=25, start=0, duration=50, url="media/A.mp4")
    c1.effects.append(otio.schema.LinearTimeWarp(name="Speed", time_scalar=2.0))
    c1.markers.append(otio.schema.Marker(name="M1", marked_range=otio.opentime.TimeRange(
        otio.opentime.RationalTime(10, 25), otio.opentime.RationalTime(5, 25))))
    c1.media_reference.available_range = otio.opentime.TimeRange(
        otio.opentime.RationalTime(0, 30), otio.opentime.RationalTime(120, 30))
    c2 = new_clip("B.mp4", rate=30, start=0, duration=90, url="media/B.mp4")
    tr = otio.schema.Transition(
        name="Cross Dissolve",
        transition_type=otio.schema.TransitionTypes.SMPTE_Dissolve,
        in_offset=otio.opentime.RationalTime(12, 25),
        out_offset=otio.opentime.RationalTime(12, 25),
    )
    v.append(c1)
    v.append(tr)
    v.append(c2)
    v.append(new_gap(25, 25))
    tl.tracks.append(v)
    tl.global_start_time = otio.opentime.RationalTime(100, 25)

    out = tmp_path / "standard.otioz"
    write_timeline(tl, out, "otioz", Options(jianying=False, copy_media=False))

    with zipfile.ZipFile(out) as z:
        assert z.read("version.txt").decode("utf-8") == "1.0.0"
        doc = json.loads(z.read("content.otio").decode("utf-8"))
    text = json.dumps(doc, ensure_ascii=False)
    assert "LinearTimeWarp.1" in text
    assert "Transition.1" in text
    assert "Marker.2" in text
    assert '"effects"' in text
    assert doc["metadata"]["custom"] == {"project": "A"}
    assert "otioz_timeline_rate" not in (doc["metadata"].get("otio_bridge") or {})
    assert "jianying" not in doc["metadata"]
    assert doc["global_start_time"] == {"OTIO_SCHEMA": "RationalTime.1", "value": 100, "rate": 25}
    kids = doc["tracks"]["children"][0]["children"]
    assert [k["OTIO_SCHEMA"] for k in kids] == ["Clip.2", "Transition.1", "Clip.2", "Gap.1"]
    assert kids[0]["source_range"]["duration"]["rate"] == 25
    assert kids[2]["source_range"]["duration"]["rate"] == 30
    ref = kids[0]["media_references"]["DEFAULT_MEDIA"]
    assert ref["available_range"]["duration"]["rate"] == 30

    # 标准 OTIOZ 可被官方适配器直接读出，且回读后信息不丢
    tl2 = read_timeline(out, "otioz")
    assert isinstance(tl2.tracks[0][0].effects[0], otio.schema.LinearTimeWarp)
    assert isinstance(tl2.tracks[0][1], otio.schema.Transition)
    assert len(tl2.tracks[0][0].markers) == 1
    assert tl2.metadata["custom"]["project"] == "A"


def test_standard_otioz_fps_keeps_media_available_range(tmp_path):
    """标准 OTIOZ 指定 fps 时只统一轨道时间，媒体 available_range 原速率不动、不写自定义元数据。"""
    import opentimelineio as otio
    from timerliner.otio_utils import new_clip, new_track, set_timeline_rate

    tl = otio.schema.Timeline(name="标准 fps")
    set_timeline_rate(tl, 25)
    v = new_track("V1", "Video")
    c = new_clip("A.mp4", rate=25, start=25, duration=50, url="media/A.mp4")  # 2 秒
    c.media_reference.available_range = otio.opentime.TimeRange(
        otio.opentime.RationalTime(0, 30), otio.opentime.RationalTime(120, 30))
    v.append(c)
    tl.tracks.append(v)

    out = tmp_path / "std_fps.otioz"
    write_timeline(tl, out, "otioz", Options(jianying=False, fps=30, copy_media=False))
    with zipfile.ZipFile(out) as z:
        assert z.read("version.txt").decode("utf-8") == "1.0.0"
        doc = json.loads(z.read("content.otio").decode("utf-8"))
    k = doc["tracks"]["children"][0]["children"][0]
    assert k["source_range"]["duration"] == {"OTIO_SCHEMA": "RationalTime.1", "value": 60, "rate": 30}
    ref = k["media_references"]["DEFAULT_MEDIA"]
    assert ref["available_range"]["duration"]["rate"] == 30
    assert "otioz_timeline_rate" not in ((doc.get("metadata") or {}).get("otio_bridge") or {})
