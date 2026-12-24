"""帧、秒、时间码与 FCPXML RationalTime 的换算工具。"""
from __future__ import annotations

import re
from fractions import Fraction


def fps_fraction(fps) -> Fraction:
    """把常见帧率（25 / 29.97 / 30000/1001 ...）规整为 Fraction。"""
    if isinstance(fps, Fraction):
        return fps
    if isinstance(fps, str) and "/" in fps:
        return Fraction(fps).limit_denominator(1001)
    return Fraction(float(fps)).limit_denominator(1001)


def fps_float(fps) -> float:
    return float(fps_fraction(fps))


def nominal_fps(fps) -> int:
    """时间码用的整数帧率（29.97 -> 30, 23.976 -> 24）。"""
    f = fps_fraction(fps)
    n = round(float(f))
    return n if n > 0 else 24


def is_drop_frame_rate(fps) -> bool:
    f = fps_fraction(fps)
    return f.denominator != 1 and nominal_fps(f) in (30, 60)


def parse_seconds(text) -> Fraction:
    """解析 FCPXML / 简单秒字符串为 Fraction 秒。

    支持 '0s'、'100/2400s'、'12.5s'、'12.5'、整数。
    """
    s = str(text).strip()
    if not s:
        return Fraction(0)
    if s.endswith("s"):
        s = s[:-1].strip()
    if "/" in s:
        num, den = s.split("/", 1)
        return Fraction(int(float(num)), int(float(den)))
    return Fraction(str(float(s))).limit_denominator(10 ** 6)


def format_seconds(seconds, rate=None) -> str:
    """输出 FCPXML 接受的时间字符串：优先帧对齐的分数形式 'N/Rs'。"""
    sec = Fraction(seconds)
    if sec.denominator == 1:
        return f"{sec.numerator}s"
    if rate is not None:
        rf = fps_fraction(rate)
        frames = sec * rf
        if abs(frames - round(frames)) < Fraction(1, 1000):
            total = Fraction(round(frames)) / rf
            if total.denominator == 1:
                return f"{total.numerator}s"
            return f"{total.numerator}/{total.denominator}s"
    return f"{sec.numerator}/{sec.denominator}s"


def seconds_to_frames(seconds, fps) -> int:
    f = fps_fraction(fps)
    frames = Fraction(seconds) * f
    return int(round(frames))


def frames_to_seconds(frames, fps) -> Fraction:
    return Fraction(int(frames)) / fps_fraction(fps)


# ---------------------------------------------------------------------------
# 时间码 <-> 帧
# ---------------------------------------------------------------------------

_TC_RE = re.compile(r"^\s*(\d{1,2}):(\d{1,2}):(\d{1,2})([:;])(\d{1,3})\s*$")


def parse_timecode(tc: str, fps) -> int:
    """解析 'HH:MM:SS:FF' 或丢帧 'HH:MM:SS;FF'，返回从 00:00:00:00 起算的帧数。"""
    m = _TC_RE.match(str(tc))
    if not m:
        raise ValueError(f"无法解析时间码: {tc!r}")
    h, mi, s, sep, f = m.groups()
    h, mi, s, f = int(h), int(mi), int(s), int(f)
    nf = nominal_fps(fps)
    total = ((h * 60 + mi) * 60 + s) * nf + f
    drop = sep == ";" and nf in (30, 60)
    if drop or (is_drop_frame_rate(fps) and sep == ";"):
        drop_n = 2 if nf == 30 else 4
        total_minutes = h * 60 + mi
        total -= drop_n * (total_minutes - total_minutes // 10)
    return total


def format_timecode(frames: int, fps, drop_frame: bool | None = None) -> str:
    """帧数 -> 'HH:MM:SS:FF'（丢帧帧率且 drop_frame=True 时用 ';'）。"""
    frames = int(round(frames))
    f = fps_fraction(fps)
    nf = nominal_fps(f)
    if drop_frame is None:
        drop_frame = is_drop_frame_rate(f)
    drop = bool(drop_frame) and nf in (30, 60)

    if drop:
        drop_n = 2 if nf == 30 else 4
        frames_per_10min = int(round(float(f) * 600))  # 17982 @29.97
        frames_per_min = nf * 60 - drop_n             # 1798 @29.97
        frames_per_hour = int(round(float(f) * 3600))
        frames_per_24h = frames_per_hour * 24
        frame_number = frames % frames_per_24h
        d = frame_number // frames_per_10min
        m = frame_number % frames_per_10min
        if m > drop_n:
            frame_number += drop_n * 9 * d + drop_n * ((m - drop_n) // frames_per_min)
        else:
            frame_number += drop_n * 9 * d
        frames = frame_number

    ff = frames % nf
    total_s = frames // nf
    ss = total_s % 60
    total_m = total_s // 60
    mm = total_m % 60
    hh = total_m // 60
    sep = ";" if drop else ":"
    return f"{hh:02d}:{mm:02d}:{ss:02d}{sep}{ff:02d}"
