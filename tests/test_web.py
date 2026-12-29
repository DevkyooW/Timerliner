"""Web UI 后端端到端测试：任务创建/执行、输出路径与文件名、重启服务、关闭服务。"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
import requests

from timerliner.formats import write_timeline
from timerliner.web.server import build_command, build_task_spec

from .sample import make_sample_timeline

ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class UIServer:
    def __init__(self, tmp_path: Path):
        self.port = _free_port()
        self.data_dir = tmp_path / "ui-data"
        self.base = f"http://127.0.0.1:{self.port}"
        self.log_path = tmp_path / "ui-server.log"
        self._log = open(self.log_path, "wb")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "timerliner.web", "--host", "127.0.0.1",
             "--port", str(self.port), "--data-dir", str(self.data_dir), "--no-browser"],
            cwd=str(ROOT), stdout=self._log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        )

    def wait_health(self, timeout: float = 20.0) -> dict:
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                r = requests.get(self.base + "/api/health", timeout=2)
                if r.status_code == 200:
                    return r.json()
            except Exception as exc:  # noqa: BLE001
                last = exc
            time.sleep(0.2)
        raise AssertionError(f"服务未在 {timeout}s 内就绪: {last}\n{self.log_text()}")

    def log_text(self) -> str:
        try:
            self._log.flush()
            return self.log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
        except Exception:
            return ""

    def close(self):
        try:
            requests.post(self.base + "/api/service/shutdown", timeout=3)
        except Exception:
            pass
        time.sleep(0.6)
        try:
            if self.proc.poll() is None:
                self.proc.kill()
        except Exception:
            pass
        try:
            self._log.close()
        except Exception:
            pass


def _wait_task(base: str, task_id: str, timeout: float = 40.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = requests.get(f"{base}/api/tasks/{task_id}", timeout=5)
        assert r.status_code == 200, r.text
        task = r.json()["task"]
        if task["status"] in ("succeeded", "failed", "cancelled", "interrupted"):
            return task
        time.sleep(0.2)
    raise AssertionError("任务超时未完成")


def test_build_task_spec_rules(tmp_path):
    src = tmp_path / "demo.fcpxml"
    src.write_text("<fcpxml/>", encoding="utf-8")
    outdir = tmp_path / "out"

    spec = build_task_spec({"kind": "convert", "input": str(src), "outputDir": str(outdir),
                            "outputName": "demo", "toFormat": "otio"})
    assert spec["output"] == str((outdir / "demo.otio").resolve())
    assert spec["to_format"] == "otio"
    assert spec["options"]["fcpxml_version"] == "1.7"

    # 自动按扩展名判断格式 + 默认文件名
    spec = build_task_spec({"kind": "convert", "input": str(src), "outputDir": str(outdir),
                            "outputName": "x.xml", "toFormat": "auto"})
    assert spec["to_format"] == "xmeml"
    assert spec["output"].endswith("x.xml")

    # 不带扩展名时按 toFormat 补全
    spec = build_task_spec({"kind": "convert", "input": str(src), "outputDir": str(outdir),
                            "outputName": "plain", "toFormat": "edl"})
    assert spec["output"].endswith("plain.edl")

    # 空文件名 → 输入名 + 新扩展名
    spec = build_task_spec({"kind": "convert", "input": str(src), "outputDir": str(outdir),
                            "outputName": "", "toFormat": "otio"})
    assert Path(spec["output"]).name == "demo.otio"

    # 重名自动加 _1
    (outdir / "demo.otio").write_text("x", encoding="utf-8")
    spec = build_task_spec({"kind": "convert", "input": str(src), "outputDir": str(outdir),
                            "outputName": "demo.otio", "toFormat": "auto"})
    assert Path(spec["output"]).name == "demo_1.otio"

    # 覆盖开关
    spec = build_task_spec({"kind": "convert", "input": str(src), "outputDir": str(outdir),
                            "outputName": "demo.otio", "toFormat": "auto", "overwrite": True})
    assert Path(spec["output"]).name == "demo.otio"
    assert spec["options"]["xml_source"] == "auto"
    assert "--xml-source" not in build_command(spec)

    # XML 来源软件：手动选择 → 传给 CLI 的 --xml-source
    spec = build_task_spec({"kind": "convert", "input": str(src), "outputDir": str(outdir),
                            "outputName": "a.otio", "toFormat": "otio",
                            "options": {"xmlSource": "resolve"}})
    assert spec["options"]["xml_source"] == "resolve"
    cmd = build_command(spec)
    i = cmd.index("--xml-source")
    assert cmd[i + 1] == "resolve"
    # inspect 任务也带 xml_source
    spec = build_task_spec({"kind": "inspect", "input": str(src), "outputDir": str(outdir),
                            "options": {"xmlSource": "premiere"}})
    assert "--xml-source" in build_command(spec)
    with pytest.raises(ValueError, match="xmlSource"):
        build_task_spec({"kind": "convert", "input": str(src), "outputDir": str(outdir),
                         "outputName": "b.otio", "toFormat": "otio",
                         "options": {"xmlSource": "solidworks"}})

    # 文件名不能带路径分隔符
    with pytest.raises(ValueError, match="文件名"):
        build_task_spec({"kind": "convert", "input": str(src), "outputDir": str(outdir),
                         "outputName": "sub/demo.otio", "toFormat": "auto"})

    # 写 .drp 必须带模板
    with pytest.raises(ValueError, match="模板"):
        build_task_spec({"kind": "convert", "input": str(src), "outputDir": str(outdir),
                         "outputName": "a.drp", "toFormat": "drp"})

    # extract 输出是目录名
    spec = build_task_spec({"kind": "extract", "input": str(src), "outputDir": str(outdir),
                            "outputName": ""})
    assert Path(spec["output"]).name == "demo_extracted"

    # inspect 默认输出 json
    spec = build_task_spec({"kind": "inspect", "input": str(src), "outputDir": str(outdir)})
    assert Path(spec["output"]).name == "demo_inspect.json"

    # 不存在的输入
    with pytest.raises(ValueError, match="输入不存在"):
        build_task_spec({"kind": "convert", "input": str(tmp_path / "nope.fcpxml"),
                         "outputDir": str(outdir), "outputName": "a.otio", "toFormat": "otio"})


def test_web_ui_e2e(tmp_path):
    srv = UIServer(tmp_path)
    try:
        health = srv.wait_health()
        first_pid = health["pid"]
        assert health["ok"] is True

        # 静态页面
        r = requests.get(srv.base + "/", timeout=5)
        assert r.status_code == 200 and "Timerliner" in r.text and "任务列表" in r.text
        r = requests.get(srv.base + "/static/app.js", timeout=5)
        assert r.status_code == 200 and "doRestart" in r.text
        r = requests.get(srv.base + "/static/style.css", timeout=5)
        assert r.status_code == 200

        # 格式列表与浏览
        fmts = requests.get(srv.base + "/api/formats", timeout=5).json()
        names = {f["name"] for f in fmts["formats"]}
        assert {"otio", "otioz", "fcpxml", "xmeml", "drt", "drp", "edl", "aaf", "jypack"} <= names
        br = requests.get(srv.base + "/api/browse", params={"path": str(tmp_path)}, timeout=5).json()
        assert Path(br["path"]).resolve() == tmp_path.resolve()

        # XML 来源自动识别接口
        prem = tmp_path / "premiere_export.xml"
        prem.write_text(
            '<?xml version="1.0"?><xmeml version="4"><sequence id="s"><name>P</name>'
            '<rate><timebase>25</timebase><ntsc>FALSE</ntsc></rate><media><video><track>'
            '<clipitem id="c1"><name>a.mp4</name><start>0</start><end>25</end><in>0</in><out>25</out>'
            '<pproTicksIn>254016000000</pproTicksIn></clipitem></track></video></media>'
            '</sequence></xmeml>', encoding="utf-8")
        det = requests.get(srv.base + "/api/detect", params={"path": str(prem)}, timeout=5).json()
        assert det["app"] == "premiere" and det["confidence"] == "high"
        r = requests.get(srv.base + "/api/detect", params={"path": str(tmp_path / "nope.xml")}, timeout=5)
        assert r.status_code == 400

        # 准备输入
        src = tmp_path / "in" / "demo.fcpxml"
        write_timeline(make_sample_timeline(), src, "fcpxml")
        out_dir = tmp_path / "out"

        # 1) 转换任务：指定输出目录 + 文件名
        payload = {"kind": "convert", "input": str(src), "outputDir": str(out_dir),
                   "outputName": "result", "toFormat": "otio"}
        r = requests.post(srv.base + "/api/tasks", json=payload, timeout=5)
        assert r.status_code == 201, r.text
        task = r.json()["task"]
        assert task["output"] == str((out_dir / "result.otio").resolve())
        done = _wait_task(srv.base, task["id"])
        assert done["status"] == "succeeded", done
        assert done["output_exists"] is True
        assert Path(done["output"]).is_file()
        assert '"ok": true' in done["log"]
        assert "任务完成" in done["log"]

        # 2) 同名再建一个（不覆盖）→ 自动 _1
        r = requests.post(srv.base + "/api/tasks", json=payload, timeout=5)
        assert r.status_code == 201
        done2 = _wait_task(srv.base, r.json()["task"]["id"])
        assert done2["status"] == "succeeded"
        assert Path(done2["output"]).name == "result_1.otio"
        assert Path(done2["output"]).is_file()

        # 3) inspect 任务：输出写到指定文件
        payload = {"kind": "inspect", "input": str(src), "outputDir": str(out_dir),
                   "outputName": "summary.json"}
        r = requests.post(srv.base + "/api/tasks", json=payload, timeout=5)
        assert r.status_code == 201
        t3 = _wait_task(srv.base, r.json()["task"]["id"])
        assert t3["status"] == "succeeded", t3
        summary = json.loads(Path(t3["output"]).read_text(encoding="utf-8"))
        assert summary["track_count"] == 3

        # 4) 参数错误返回 400
        r = requests.post(srv.base + "/api/tasks", json={"kind": "convert", "input": str(tmp_path / "missing.otio"),
                                                         "outputDir": str(out_dir)}, timeout=5)
        assert r.status_code == 400 and "输入不存在" in r.json()["error"]
        r = requests.post(srv.base + "/api/tasks", json={"kind": "convert", "input": str(src),
                                                         "outputDir": str(out_dir), "outputName": "a/b.otio"}, timeout=5)
        assert r.status_code == 400

        # 任务列表
        lst = requests.get(srv.base + "/api/tasks", timeout=5).json()
        assert len(lst["tasks"]) == 3
        assert "log" not in lst["tasks"][0]  # 列表不带日志

        # 5) 重启服务：新 PID、同一端口、任务仍在
        r = requests.post(srv.base + "/api/service/restart", json={}, timeout=5)
        assert r.status_code == 200 and r.json()["new_pid"] != first_pid
        deadline = time.time() + 30
        new_pid = None
        while time.time() < deadline:
            try:
                h = requests.get(srv.base + "/api/health", timeout=2).json()
                if h["pid"] != first_pid:
                    new_pid = h["pid"]
                    break
            except Exception:
                pass
            time.sleep(0.3)
        assert new_pid is not None, srv.log_text()
        lst = requests.get(srv.base + "/api/tasks", timeout=5).json()
        assert len(lst["tasks"]) == 3
        assert all(t["status"] == "succeeded" for t in lst["tasks"])

        # 6) 关闭服务：整个进程退出，端口不可用
        r = requests.post(srv.base + "/api/service/shutdown", json={}, timeout=5)
        assert r.status_code == 200
        deadline = time.time() + 10
        down = False
        while time.time() < deadline:
            try:
                requests.get(srv.base + "/api/health", timeout=1)
            except Exception:
                down = True
                break
            time.sleep(0.2)
        assert down, "关闭服务后端口仍可访问"
    finally:
        srv.close()
        # 重启出来的新进程如果还活着，按 PID 结束
        try:
            h = requests.get(srv.base + "/api/health", timeout=1).json()
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/PID", str(h["pid"])], capture_output=True)
            else:
                os.kill(h["pid"], 15)
        except Exception:
            pass


def test_static_ui_target_format_and_xml_only_preview():
    """UI：直接选目标格式（无 OTIO 模式滑块）；仅 XML 输入才显示来源选择并预览。"""
    static = ROOT / "src" / "timerliner" / "web" / "static"
    html = (static / "index.html").read_text(encoding="utf-8")
    js = (static / "app.js").read_text(encoding="utf-8")
    assert 'id="f-mode"' not in html and "转换模式" not in html
    assert 'id="f-to"' in html and "目标格式" in html
    assert 'id="wrap-xmlsrc"' in html and "field hidden\" id=\"wrap-xmlsrc\"" in html
    assert 'id="f-xml-preview"' in html and 'id="f-input-hint"' in html and 'id="f-compat"' in html
    assert 'id="wrap-jypack"' in html and 'id="jp-media"' in html
    assert 'data-browse="dir" data-target="f-input"' in html
    # OTIOZ 专属「剪映优化」勾选框
    assert 'id="wrap-jianying"' in html and 'id="f-jianying"' in html and "剪映优化" in html
    assert "syncJianyingCheckbox" in js and "jianyingOptimize" in js
    assert "can_write" in js and "SOURCE_ONLY_FORMATS" in js
    assert "/api/preview" in js and "renderXmlVisibility" in js and "renderCompatHint" in js
    assert "runPreview" in js and "syncTargetOptions" in js


def test_media_relink_modal_and_plan_api_present():
    """素材链接弹窗与 /api/media/plan 接口的静态检查。"""
    static = ROOT / "src" / "timerliner" / "web" / "static"
    html = (static / "index.html").read_text(encoding="utf-8")
    js = (static / "app.js").read_text(encoding="utf-8")
    server_py = (ROOT / "src" / "timerliner" / "web" / "server.py").read_text(encoding="utf-8")
    assert 'id="relink-modal"' in html and 'id="relink-continue"' in html and 'id="relink-add-dir"' in html
    assert "/api/media/plan" in js and "prepareMediaPack" in js and "mediaMap" in js
    assert "relinkDirs" in js and "手动选择文件" in js
    assert "/api/media/plan" in server_py
    assert "media_map" in server_py and "relink_dirs" in server_py


def test_native_picker_fills_input_target():
    """原生选择器返回后必须把路径回填到对应输入框（含文件夹 / 文件）。"""
    js = (ROOT / "src" / "timerliner" / "web" / "static" / "app.js").read_text(encoding="utf-8")
    assert "browse.target = targetId;" in js
    assert "setTargetValue(r.path, targetId);" in js
    # 输入框同时有「选择文件」「选文件夹」两个入口（DRA / 剪映草稿是文件夹，DRP / DRT 是文件）
    html = (ROOT / "src" / "timerliner" / "web" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'data-browse="file" data-target="f-input"' in html
    assert 'data-browse="dir" data-target="f-input"' in html


def test_otioz_jianying_optimize_option_wiring(tmp_path):
    """OTIOZ 剪映优化勾选状态贯通 spec → CLI（--no-jianying）。"""
    src = tmp_path / "demo.fcpxml"
    src.write_text("<fcpxml/>", encoding="utf-8")
    base = {"kind": "convert", "input": str(src), "outputDir": str(tmp_path / "out"),
            "outputName": "out.otioz", "toFormat": "otioz"}

    spec = build_task_spec(base)
    assert spec["options"]["jianying"] is True
    assert "--no-jianying" not in build_command(spec)

    spec = build_task_spec({**base, "options": {"jianyingOptimize": False}})
    assert spec["options"]["jianying"] is False
    assert "--no-jianying" in build_command(spec)

    spec = build_task_spec({**base, "options": {"jianyingOptimize": True}})
    assert spec["options"]["jianying"] is True
    assert "--no-jianying" not in build_command(spec)


# ---------------------------------------------------------------- 素材搜索：文件视图 / 缩略图 / 弱匹配对比

def _ffmpeg_exe():
    import shutil
    return shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")


def test_media_search_view_and_compare_window_static():
    """文件搜索视图（缩略图 / 列表+大中小图标 / 转圈）与弱匹配对比窗口的静态检查。"""
    static = ROOT / "src" / "timerliner" / "web" / "static"
    html = (static / "index.html").read_text(encoding="utf-8")
    js = (static / "app.js").read_text(encoding="utf-8")
    css = (static / "style.css").read_text(encoding="utf-8")
    server_py = (ROOT / "src" / "timerliner" / "web" / "server.py").read_text(encoding="utf-8")

    # 文件视图 + 四种视图模式
    assert 'id="search-modal"' in html and 'id="search-results"' in html and 'id="search-modes"' in html
    for mode in ('data-view="list"', 'data-view="lg"', 'data-view="md"', 'data-view="sm"'):
        assert mode in html, mode
    assert "VIEW_MODES" in js and "setViewMode" in js and "timerliner-view" in js
    for cls in (".file-view.view-list", ".file-view.view-lg", ".file-view.view-md", ".file-view.view-sm"):
        assert cls in css, cls

    # 有匹配才取缩略图；加载中 / 失败有占位
    assert "/api/media/thumb" in js and "thumbHtml" in js
    assert ".thumb-wrap" in css and ".thumb-wrap.loading" in css and ".thumb-wrap.noimg" in css
    assert "rl-thumbs" in js and "data-rl-thumb" in js

    # 选定文件夹搜索 → 转圈 + 实时进度
    assert 'id="search-busy"' in html and 'id="relink-busy"' in html and 'class="spinner"' in html
    assert ".spinner" in css and "setBusy" in js and "/api/media/progress" in js and "rescanMedia" in js

    # 弱匹配 → 新窗口：候选缩略图 + 属性（含时间码）+ 所需文件应当有的属性
    assert 'id="compare-modal"' in html and 'id="compare-expected"' in html and 'id="compare-list"' in html
    assert "#compare-modal { z-index: 60; }" in css
    assert "openCompare" in js and "compareRows" in js and "expectedRows" in js
    assert "时间码" in js and "所需文件应当有的属性" in html

    # 后端接口
    for route in ('"/api/media/thumb"', '"/api/media/probe"', '"/api/media/progress"'):
        assert route in server_py, route
    assert "def media_thumb(" in server_py and "_prune_thumb_cache" in server_py


@pytest.mark.skipif(not _ffmpeg_exe(), reason="未安装 ffmpeg")
def test_media_thumb_and_probe_functions(tmp_path):
    """缩略图：视频抽帧 / 音频波形 / 指定秒数 / 磁盘缓存；非媒体与缺文件报错。"""
    from timerliner.media_resolve import describe_media
    from timerliner.web.server import media_thumb

    exe = _ffmpeg_exe()
    vid = tmp_path / "素材.mp4"
    subprocess.run([exe, "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=25",
                    "-t", "2", "-pix_fmt", "yuv420p", str(vid)], check=True)
    wav = tmp_path / "声音.wav"
    subprocess.run([exe, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                    str(wav)], check=True)
    cache = tmp_path / "thumbs"

    data, ctype = media_thumb(vid, 160, cache)
    assert ctype == "image/jpeg" and data[:3] == b"\xff\xd8\xff"
    assert list(cache.glob("*.jpg")), "应写入磁盘缓存"
    again, _ = media_thumb(vid, 160, cache)
    assert again == data

    data, ctype = media_thumb(wav, 160, cache)
    assert ctype == "image/png" and data[:4] == b"\x89PNG"

    data, _ = media_thumb(vid, 320, cache, seek=1.0)
    assert data[:3] == b"\xff\xd8\xff"

    with pytest.raises(ValueError):
        media_thumb(tmp_path / "不存在.mp4", 160, cache)
    txt = tmp_path / "a.txt"
    txt.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError):
        media_thumb(txt, 160, cache)

    info = describe_media(vid)
    assert info["frames"] == 50 and abs(info["fps"] - 25) < 0.01
    assert info["width"] == 320 and info["height"] == 180 and info["size"] > 0
    assert "timecode" in info and info["mtime"]


def test_media_api_routes(tmp_path):
    """/api/media/probe、/api/media/progress、/api/media/thumb 三个接口的路由行为。"""
    srv = UIServer(tmp_path)
    try:
        srv.wait_health()

        r = requests.get(srv.base + "/api/media/progress", timeout=5)
        assert r.status_code == 200 and r.json()["active"] is False

        r = requests.get(srv.base + "/api/media/probe", params={"path": str(tmp_path / "nope.mp4")}, timeout=5)
        assert r.status_code == 400

        r = requests.get(srv.base + "/api/media/thumb", timeout=5)
        assert r.status_code == 400

        txt = tmp_path / "a.txt"
        txt.write_text("x", encoding="utf-8")
        r = requests.get(srv.base + "/api/media/thumb", params={"path": str(txt), "w": 160}, timeout=20)
        assert r.status_code in (404, 503)

        if _ffmpeg_exe():
            vid = tmp_path / "v.mp4"
            subprocess.run([_ffmpeg_exe(), "-v", "error", "-f", "lavfi",
                            "-i", "testsrc=size=320x180:rate=25", "-t", "2",
                            "-pix_fmt", "yuv420p", str(vid)], check=True)
            r = requests.get(srv.base + "/api/media/thumb", params={"path": str(vid), "w": 160}, timeout=60)
            assert r.status_code == 200, r.text
            assert r.headers["Content-Type"] == "image/jpeg" and r.content[:3] == b"\xff\xd8\xff"
            r = requests.get(srv.base + "/api/media/probe", params={"path": str(vid)}, timeout=30)
            assert r.status_code == 200 and r.json()["file"]["frames"] == 50
    finally:
        srv.close()
