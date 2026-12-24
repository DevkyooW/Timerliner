"""中文目录 / 含空格路径的回归测试（文件选择器、资源管理器定位、Web 端到端）。

- PowerShell WinForms 选择器相关用例只在 Windows 上跑；
- 「打开位置」与中文 / 空格路径端到端用例在 Windows 与 macOS 上都要跑（双端兼容）。
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

from otio_bridge.web import server as web_server

nt_only = pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell WinForms 选择器")


@nt_only
def test_pick_prelude_forces_utf8_and_result_file():
    # 选择结果不依赖控制台编码
    for script in (web_server._PICK_PS_FILE, web_server._PICK_PS_DIR):
        assert "OB_PICK_OUT" in script
        assert "[Console]::OutputEncoding" in script
        assert "Write-PickResult" in script


@nt_only
def test_pick_powershell_returns_chinese_and_space_path(monkeypatch):
    expected = r"C:\Users\caojiayang\Downloads\新建项目 7.drp"
    fake = (web_server._PICK_PS_PRELUDE
            + "\nWrite-PickResult '" + expected + "'\n")
    monkeypatch.setattr(web_server, "_PICK_PS_FILE", fake)
    got = web_server._pick_with_powershell("file", "", "选择文件")
    assert got == expected


@nt_only
def test_pick_powershell_cancel_returns_empty(monkeypatch):
    fake = web_server._PICK_PS_PRELUDE + "\nWrite-PickResult ''\n"
    monkeypatch.setattr(web_server, "_PICK_PS_FILE", fake)
    assert web_server._pick_with_powershell("file", "", "选择文件") == ""


def test_reveal_quotes_paths_with_spaces(monkeypatch, tmp_path):
    p = tmp_path / "中文 目录 测试" / "新建项目 7.drp"
    p.parent.mkdir(parents=True)
    p.write_bytes(b"x")
    calls = []
    monkeypatch.setattr(web_server.subprocess, "Popen", lambda cmd, *a, **k: calls.append(cmd))
    res = web_server.RequestHandler._reveal(None, str(p))
    assert res["ok"] is True
    assert len(calls) == 1
    if os.name == "nt":
        assert calls[0] == f'explorer /select,"{p}"'
    elif sys.platform == "darwin":
        assert calls[0] == ["open", "-R", str(p)]
    else:
        assert calls[0] == ["xdg-open", str(p.parent)]


def test_reveal_opens_directory_without_empty_arg(monkeypatch, tmp_path):
    """目录不能给 open 传空串参数（macOS 上会当成文件名报错）。"""
    d = tmp_path / "输出 目录 测试"
    d.mkdir()
    calls = []
    monkeypatch.setattr(web_server.subprocess, "Popen", lambda cmd, *a, **k: calls.append(cmd))
    monkeypatch.setattr(web_server.os, "startfile",
                        lambda p: calls.append(["startfile", p]), raising=False)
    res = web_server.RequestHandler._reveal(None, str(d))
    assert res["ok"] is True
    assert len(calls) == 1
    if os.name == "nt":
        assert calls[0][0] == "startfile"
    elif sys.platform == "darwin":
        assert calls[0] == ["open", str(d)]
        assert "" not in calls[0]
    else:
        assert calls[0] == ["xdg-open", str(d)]


def test_web_e2e_chinese_space_paths(tmp_path):
    requests = pytest.importorskip("requests")
    from .test_web import UIServer, _wait_task

    # 输入目录：中文 + 空格
    in_dir = tmp_path / "中文 目录 测试"
    in_dir.mkdir()
    src = in_dir / "示例 时间线.fcpxml"
    shutil.copy(Path(__file__).resolve().parent / "fixtures" / "sample_timeline.fcpxml", src)

    out_dir = tmp_path / "输出 目录 测试"
    out_name = "我的 时间线.otio"

    srv = UIServer(tmp_path)
    try:
        srv.wait_health()
        base = srv.base

        r = requests.get(base + "/api/browse", params={"path": str(in_dir)}, timeout=10)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["path"] == str(in_dir.resolve())
        assert any(f["name"] == "示例 时间线.fcpxml" for f in body["files"])

        r = requests.get(base + "/api/preview", params={"path": str(src)}, timeout=30)
        assert r.status_code == 200, r.text
        assert r.json().get("format") == "fcpxml"

        r = requests.get(base + "/api/timelines", params={"path": str(src)}, timeout=30)
        assert r.status_code == 200, r.text
        assert r.json()["count"] >= 1

        r = requests.post(base + "/api/tasks", json={
            "kind": "convert", "input": str(src), "outputDir": str(out_dir),
            "outputName": out_name, "toFormat": "otio", "timelines": "all",
        }, timeout=10)
        assert r.status_code == 201, r.text
        task = _wait_task(base, r.json()["task"]["id"], timeout=60)
        assert task["status"] == "succeeded", task.get("error", "") + "\n" + task.get("log", "")[-500:]
        out_file = out_dir / out_name
        assert out_file.is_file() and out_file.stat().st_size > 0
        # 任务回传的输出路径中文未被破坏
        assert str(out_file.resolve()) in (task.get("outputs") or [str(out_file.resolve())])
    finally:
        srv.close()
