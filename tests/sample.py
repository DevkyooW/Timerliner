import opentimelineio as otio

from otio_bridge.otio_utils import (
    add_marker,
    new_clip,
    new_gap,
    new_track,
    set_timeline_rate,
)


def make_sample_timeline():
    """25fps，V1: A(2s，源偏移1s) + gap(1s) + B(3s)；V2: 标题图(2.4s)；A1: 音乐(6s)；带时间线标记。"""
    tl = otio.schema.Timeline(name="Demo Timeline")
    set_timeline_rate(tl, 25)

    v1 = new_track("V1", "Video")
    v1.append(new_clip("A.mp4", rate=25, start=25, duration=50, url="media/A.mp4"))
    v1.append(new_gap(25, 25))
    v1.append(new_clip("B.mp4", rate=25, start=0, duration=75, url="media/B.mp4"))
    tl.tracks.append(v1)

    v2 = new_track("V2", "Video")
    v2.append(new_gap(25, 25))
    v2.append(new_clip("title.png", rate=25, start=0, duration=60, url="media/title.png"))
    tl.tracks.append(v2)

    a1 = new_track("A1", "Audio")
    a1.append(new_clip("music.wav", rate=25, start=10, duration=150, url="media/music.wav", media_kind="audio"))
    tl.tracks.append(a1)

    add_marker(tl.tracks, "chapter-1", 25, 25, 25)
    return tl
