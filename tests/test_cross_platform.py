"""双端兼容（Windows + macOS）回归测试。

覆盖：平台无关的路径 / URL 规范化（pathspec）、各写出端的 file URI 与文件名、
包内路径落盘安全、macOS 原生文件选择器与「打开位置」、EDL 换行、CLI 退出码透传。
所有断言在两个平台上都必须成立（除非显式 skipif）。
"""
from __future__ import annotations

import os
import sys
import zipfile
from pathlib import Path

import pytest

from otio_bridge import pathspec as ps
from otio_bridge.formats import jianying
from otio_bridge.web import server as web_server

nt_only = pytest.mark.skipif(os.name == "nt", reason="只在 POSIX 上成立")
posix_only = nt_only


# ---------------------------------------------------------------------------
# pathspec：形态判断 / basename / local_path / to_file_url
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("value,expected", [
    (r"D:\dir\a.mp4", "a.mp4"),
    ("D:/dir/a.mp4", "a.mp4"),
    (r"\\server\share\x.mp4", "x.mp4"),
    ("/Users/me/a b.mp4", "a b.mp4"),
    ("media/a.mp4", "a.mp4"),
    (r"media\a.mp4", "a.mp4"),
    ("file://localhost/D:/dir/a.mp4", "a.mp4"),
    ("file:///Users/me/a%20b.mp4", "a b.mp4"),
    ("file://server/share/x.mp4", "x.mp4"),
    ("https://cdn.example.com/v/a.mp4?x=1", "a.mp4"),
    ("", ""),
])
def test_basename_treats_both_separators(value, expected):
    assert ps.basename(value) == expected


@pytest.mark.parametrize("value,expected", [
    (r"D:\dir\a.mp4", True),
    ("D:/dir/a.mp4", True),
    (r"\\server\share\x.mp4", True),
    ("/Users/me/a.mp4", True),
    ("media/a.mp4", False),
    (r"media\a.mp4", False),
    ("", False),
])
def test_is_absolute_any(value, expected):
    assert ps.is_absolute_any(value) is expected


def test_local_path_file_url_drive_letter_never_becomes_root():
    """file://localhost/D:/x.mp4 在 macOS 上不能变成根目录下的 /D:/x.mp4。"""
    p = ps.local_path("file://localhost/D:/dir/a.mp4")
    assert p is not None
    s = str(p)
    assert not s.startswith("/D:"), s
    assert ps.basename(s) == "a.mp4"
    assert ps.is_absolute_any(s) is True


def test_local_path_file_url_posix_and_unc():
    p = ps.local_path("file:///Users/me/a%20b.mp4")
    assert p == Path("/Users/me/a b.mp4")
    p2 = ps.local_path("file://server/share/x.mp4")
    assert p2 is not None and str(p2).endswith("server/share/x.mp4")
    assert ps.local_path("https://x/y.mp4") is None
    assert ps.local_path("") is None


@nt_only
def test_local_path_normalizes_backslashes_on_posix():
    """Windows 产出的 media\\a.mp4 在 macOS 上要能当相对路径解析。"""
    assert ps.local_path(r"media\a.mp4") == Path("media/a.mp4")
    assert ps.local_path(r"media\a.mp4", "/tmp/base") == Path("/tmp/base/media/a.mp4")
    # 其它平台的绝对路径不与 base_dir 拼接
    assert ps.local_path(r"D:\dir\a.mp4", "/tmp/base") == Path("D:/dir/a.mp4")


def test_to_file_url_windows_paths_are_platform_independent():
    assert ps.to_file_url(r"D:\dir\a b.mp4") == "file:///D:/dir/a%20b.mp4"
    assert ps.to_file_url("D:/dir/a.mp4") == "file:///D:/dir/a.mp4"
    assert ps.to_file_url(r"\\server\share\x.mp4") == "file://server/share/x.mp4"


def test_to_file_url_posix_absolute_and_passthrough():
    assert ps.to_file_url("/Users/me/a b.mp4") == "file:///Users/me/a%20b.mp4"
    # 已是 URL / 相对路径：原样
    assert ps.to_file_url("https://x/y.mp4") == "https://x/y.mp4"
    assert ps.to_file_url("media/a.mp4") == "media/a.mp4"
    assert ps.to_file_url("") == ""


def test_to_file_url_existing_local_path_keeps_resolve_behavior(tmp_path):
    real = tmp_path / "素材 目录" / "a.mp4"
    real.parent.mkdir(parents=True)
    real.write_bytes(b"x")
    assert ps.to_file_url(str(real)) == real.resolve().as_uri()


# ---------------------------------------------------------------------------
# 文件名 / 包内路径安全
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("a.mp4", "a.mp4"),
    ("a:b.mp4", "a_b.mp4"),
    ("a<b>.mp4", "a_b_.mp4"),
    ("CON.mp4", "_CON.mp4"),
    ("..", "clip"),
    ("", "clip"),
])
def test_sanitize_filename(raw, expected):
    assert ps.sanitize_filename(raw) == expected


def test_sanitize_filename_trims_long_names():
    out = ps.sanitize_filename("a" * 400 + ".mp4")
    assert out.endswith(".mp4")
    assert len(out.encode("utf-8")) <= 200


def test_safe_rel_parts_neutralizes_drive_and_parent():
    assert ps.safe_rel_parts(r"C:\evil\x.mp4") == ["C_", "evil", "x.mp4"]
    assert ps.safe_rel_parts("../../etc/passwd") == ["etc", "passwd"]
    assert ps.safe_rel_parts("//server/share/x.mp4") == ["server", "share", "x.mp4"]


def test_safe_join_stays_inside_root(tmp_path):
    root = tmp_path / "out"
    root.mkdir()
    target = ps.safe_join(root, r"C:\evil\..\..\x.mp4")
    assert root.resolve() in target.resolve().parents


# ---------------------------------------------------------------------------
# 写出端：file URI 与文件名（双端一致）
# ---------------------------------------------------------------------------

def test_fcpxml_media_src_for_foreign_paths():
    from otio_bridge.formats import fcpxml
    assert fcpxml._media_src(r"D:\dir\a.mp4") == "file:///D:/dir/a.mp4"
    assert fcpxml._media_src("/Users/me/a.mp4") == "file:///Users/me/a.mp4"
    assert fcpxml._media_src("media/a.mp4") == "media/a.mp4"


def test_aaf_locator_uri_for_windows_path(tmp_path):
    aaf2 = pytest.importorskip("aaf2")
    import opentimelineio as otio
    from otio_bridge.formats import write_timeline
    from otio_bridge.otio_utils import new_clip, new_track, set_timeline_rate

    tl = otio.schema.Timeline(name="t")
    set_timeline_rate(tl, 25)
    v = new_track("V1", "Video")
    v.append(new_clip("", rate=25, start=0, duration=25, url=r"D:\dir\a.mp4"))
    tl.tracks.append(v)
    out = tmp_path / "x.aaf"
    write_timeline(tl, out, "aaf")

    uris = []
    with aaf2.open(str(out)) as f:
        for mob in f.content.mobs:
            desc = getattr(mob, "descriptor", None)
            if desc is None:
                continue
            try:
                locs = desc["Locator"]
            except Exception:  # noqa: BLE001
                continue
            for loc in locs:
                try:
                    uris.append(str(loc["URLString"].value))
                except Exception:  # noqa: BLE001
                    pass
    assert "file:///D:/dir/a.mp4" in uris, uris


def test_xmeml_and_prproj_name_uses_basename(tmp_path):
    import xml.etree.ElementTree as ET

    import opentimelineio as otio
    from otio_bridge.formats import write_timeline
    from otio_bridge.otio_utils import new_clip, new_track, set_timeline_rate

    tl = otio.schema.Timeline(name="t")
    set_timeline_rate(tl, 25)
    v = new_track("V1", "Video")
    v.append(new_clip("", rate=25, start=0, duration=25, url=r"D:\dir\a.mp4"))
    tl.tracks.append(v)

    xml_out = tmp_path / "x.xml"
    write_timeline(tl, xml_out, "xmeml")
    names = [e.text for e in ET.parse(xml_out).getroot().iter("name")]
    assert "a.mp4" in names, names
    assert not any(n and n.startswith("D:") for n in names), names

    pr_out = tmp_path / "x.prproj"
    write_timeline(tl, pr_out, "prproj")
    import gzip
    raw = pr_out.read_bytes()
    text = gzip.decompress(raw).decode("utf-8") if raw[:2] == b"\x1f\x8b" else raw.decode("utf-8")
    assert "<Name>a.mp4</Name>" in text


# ---------------------------------------------------------------------------
# OTIOZ 封包：POSIX file URL（Windows 盘符形态在 test_resolve_negative_time.py）
# ---------------------------------------------------------------------------

def test_otioz_packages_posix_file_url(tmp_path):
    import opentimelineio as otio
    from otio_bridge.formats import write_timeline
    from otio_bridge.formats.base import Options
    from otio_bridge.otio_utils import new_clip, new_track, set_timeline_rate

    real = tmp_path / "media_src" / "A.mp4"
    real.parent.mkdir(parents=True)
    real.write_bytes(b"x")
    tl = otio.schema.Timeline(name="url test")
    set_timeline_rate(tl, 24)
    v = new_track("V1", "Video")
    v.append(new_clip("A.mp4", rate=24, start=0, duration=20, url=real.as_uri()))
    tl.tracks.append(v)
    out = tmp_path / "url.otioz"
    write_timeline(tl, out, "otioz", Options(copy_media=True, jianying=True))
    with zipfile.ZipFile(out) as z:
        assert "media/A.mp4" in z.namelist()


def test_otioz_arcname_is_sanitized(tmp_path):
    """源文件名带 Windows 非法字符时，ZIP 条目名不能带反斜杠 / 冒号。"""
    import opentimelineio as otio
    from otio_bridge.formats import write_timeline
    from otio_bridge.formats.base import Options
    from otio_bridge.otio_utils import new_clip, new_track, set_timeline_rate

    src_dir = tmp_path / "src"
    src_dir.mkdir()
    real = src_dir / "a:b.mp4"          # macOS 合法、Windows 非法
    real.write_bytes(b"x")
    tl = otio.schema.Timeline(name="t")
    set_timeline_rate(tl, 24)
    v = new_track("V1", "Video")
    v.append(new_clip("a:b.mp4", rate=24, start=0, duration=20, url=str(real)))
    tl.tracks.append(v)
    out = tmp_path / "arc.otioz"
    write_timeline(tl, out, "otioz", Options(copy_media=True, jianying=True))
    with zipfile.ZipFile(out) as z:
        arcs = [n for n in z.namelist() if n.startswith("media/")]
    assert arcs and all("\\" not in a and ":" not in a for a in arcs), arcs


# ---------------------------------------------------------------------------
# 包内路径落盘安全（jypack / 剪映包）
# ---------------------------------------------------------------------------

def _make_zip(path: Path, entries: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return path


def test_jypack_extract_keeps_drive_entries_inside_outdir(tmp_path):
    pkg = _make_zip(tmp_path / "p.zip", {
        "draft_content.json": b"{}",
        "C:/evil.txt": b"x",
        "media/a.mp4": b"y",
    })
    out_dir = tmp_path / "out"
    res = jianying.extract_jypack(pkg, out_dir)
    root = out_dir.resolve()
    for w in res["written"]:
        p = Path(w["path"]).resolve()
        assert root == p or root in p.parents, p
    assert not (tmp_path / "evil.txt").exists()
    assert not Path("/C:/evil.txt").exists()


@pytest.mark.parametrize("name", ["../evil.txt", r"..\..\evil.txt", "//server/share/evil.txt"])
def test_jypack_rejects_unsafe_entries(tmp_path, name):
    pkg = _make_zip(tmp_path / "bad.zip", {name: b"x"})
    with pytest.raises(ValueError, match="不安全路径"):
        jianying.extract_jypack(pkg, tmp_path / "out")


def test_jypack_zip_name_gbk_fallback(tmp_path):
    """未置 UTF-8 标志位的中文（GBK）条目名要能正确解码。"""
    pkg = tmp_path / "gbk.zip"
    with zipfile.ZipFile(pkg, "w") as z:
        zi = zipfile.ZipInfo("素材/剪辑.mp4")
        zi.flag_bits &= ~0x800
        z.writestr(zi, b"y")
    payload = pkg.read_bytes()
    _z, names, _meta = jianying.open_zip_from_payload(payload)
    assert any("剪辑.mp4" in n for n in names), names


# ---------------------------------------------------------------------------
# EDL 换行（CMX3600 = CRLF，双端一致）
# ---------------------------------------------------------------------------

def test_edl_written_with_crlf(tmp_path):
    from otio_bridge.formats import write_timeline
    from .sample import make_sample_timeline

    out = tmp_path / "x.edl"
    write_timeline(make_sample_timeline(), out, "edl")
    raw = out.read_bytes()
    assert b"\r\n" in raw
    assert b"\n" not in raw.replace(b"\r\n", b"")


# ---------------------------------------------------------------------------
# macOS 原生选择器 / 打开位置
# ---------------------------------------------------------------------------

class _FakeProc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_pick_osascript_builds_script(monkeypatch, tmp_path):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return _FakeProc(0, "/Users/me/项目/新建 时间线.drp\n")

    monkeypatch.setattr(web_server.subprocess, "run", fake_run)
    got = web_server._pick_with_osascript("file", str(tmp_path), '选择"文件"')
    assert got == "/Users/me/项目/新建 时间线.drp"
    assert calls[0][:2] == ["osascript", "-e"]
    script = calls[0][2]
    assert "choose file" in script and '选择\\"文件\\"' in script
    assert "default location (POSIX file" in script


def test_pick_osascript_dir_strips_trailing_slash(monkeypatch, tmp_path):
    monkeypatch.setattr(web_server.subprocess, "run",
                        lambda cmd, **kw: _FakeProc(0, "/Users/me/项目/\n"))
    got = web_server._pick_with_osascript("dir", str(tmp_path), "")
    assert got == "/Users/me/项目"


def test_pick_osascript_cancel_returns_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(
        web_server.subprocess, "run",
        lambda cmd, **kw: _FakeProc(1, "", "0:0: execution error: User canceled. (-128)"))
    assert web_server._pick_with_osascript("file", "", "") == ""


def test_pick_osascript_error_raises(monkeypatch, tmp_path):
    monkeypatch.setattr(web_server.subprocess, "run",
                        lambda cmd, **kw: _FakeProc(1, "", "execution error: no GUI session"))
    with pytest.raises(RuntimeError):
        web_server._pick_with_osascript("file", "", "")


@nt_only
def test_pick_path_prefers_osascript_on_darwin(monkeypatch, tmp_path):
    monkeypatch.delenv("OTIO_BRIDGE_PICK_STUB", raising=False)
    monkeypatch.setattr(web_server.sys, "platform", "darwin", raising=False)
    monkeypatch.setattr(web_server, "_pick_with_osascript",
                        lambda mode, start, title: str(tmp_path / "picked.otio"))
    r = web_server.pick_path("file", str(tmp_path), "")
    assert r["path"] == str(tmp_path / "picked.otio")
    assert r["native"] is True and r["fallback"] is False


@nt_only
def test_pick_path_falls_back_to_web_browse(monkeypatch):
    monkeypatch.delenv("OTIO_BRIDGE_PICK_STUB", raising=False)
    monkeypatch.setattr(web_server.sys, "platform", "darwin", raising=False)

    def boom(*a, **k):
        raise RuntimeError("no gui")

    monkeypatch.setattr(web_server, "_pick_with_osascript", boom)
    monkeypatch.setattr(web_server, "_pick_with_tkinter", boom)
    r = web_server.pick_path("file", "", "")
    assert r["fallback"] is True and r["cancelled"] is True


# ---------------------------------------------------------------------------
# CLI 退出码透传（.bat / .command 脚本靠它判断成败）
# ---------------------------------------------------------------------------

def test_cli_main_propagates_exit_code(monkeypatch):
    from otio_bridge import cli
    from otio_bridge.web import server as srv

    monkeypatch.setattr(srv, "cmd_status", lambda host, port, data_dir: 7)
    assert cli.main(["ui", "--status"]) == 7


def test_cli_main_returns_zero_on_success(monkeypatch):
    from otio_bridge import cli
    from otio_bridge.web import server as srv

    monkeypatch.setattr(srv, "cmd_status", lambda host, port, data_dir: 0)
    assert cli.main(["ui", "--status"]) == 0
