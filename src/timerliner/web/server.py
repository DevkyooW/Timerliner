"""Timerliner Web 控制台后端。

- 本地 HTTP 服务（默认 127.0.0.1:8790），无鉴权，仅建议本机使用
- 任务队列：后台线程串行执行转换/检查/解包子进程，任务持久化到 data-dir/tasks.json
- 服务控制：/api/service/restart 拉起新进程并退出旧进程；/api/service/shutdown 关闭整个服务
"""
from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
import webbrowser
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from .. import __version__
from ..formats import HANDLERS, XML_SOURCE_CHOICES, detect_format, normalize_format, read_timeline
from ..formats.base import Options
from ..formats.detect import detect_file

STATIC_DIR = Path(__file__).resolve().parent / "static"
PROJECT_ROOT = Path(__file__).resolve().parents[3]
FINISHED_STATUSES = ("succeeded", "failed", "cancelled", "interrupted")
MAX_LOG_CHARS = 200_000
TASK_KINDS = ("convert", "inspect", "extract")


# ---------------------------------------------------------------------------
# 路径与格式辅助
# ---------------------------------------------------------------------------

def format_for_suffix(suffix: str) -> str | None:
    s = (suffix or "").lower()
    for name, h in HANDLERS.items():
        if s in h.extensions:
            return name
    return None


def _unique_path(p: Path) -> Path:
    if not p.exists():
        return p
    if p.is_dir() or not p.suffix:
        base, suffix = p.name, ""
    else:
        base, suffix = p.stem, p.suffix
    n = 1
    while True:
        cand = p.with_name(f"{base}_{n}{suffix}")
        if not cand.exists():
            return cand
        n += 1


def _as_bool(v) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def build_task_spec(payload: dict) -> dict:
    """校验并规整前端提交的任务请求，返回 spec（含最终输出路径）。"""
    kind = str(payload.get("kind") or payload.get("type") or "convert").strip().lower()
    if kind not in TASK_KINDS:
        raise ValueError(f"不支持的任务类型: {kind}")

    raw_input = str(payload.get("input") or "").strip().strip('"')
    if not raw_input:
        raise ValueError("请填写输入文件路径")
    input_path = Path(raw_input).expanduser()
    if not input_path.is_absolute():
        input_path = Path.cwd() / input_path
    if not input_path.exists():
        raise ValueError(f"输入不存在: {input_path}")
    input_path = input_path.resolve()

    raw_dir = str(payload.get("outputDir") or "").strip().strip('"')
    if raw_dir:
        out_dir = Path(raw_dir).expanduser()
        if not out_dir.is_absolute():
            out_dir = Path.cwd() / out_dir
    else:
        out_dir = input_path.parent
    out_dir = out_dir.resolve()
    if out_dir.exists() and not out_dir.is_dir():
        raise ValueError(f"输出地址不是目录: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)

    name = str(payload.get("outputName") or "").strip().strip('"')
    if any(ch in name for ch in ('/', '\\', ':', '*', '?', '"', '<', '>', '|')):
        raise ValueError("文件名不能包含路径分隔符或非法字符（目录请填在「输出地址」）")

    raw_opts = payload.get("options") or {}
    if not isinstance(raw_opts, dict):
        raise ValueError("options 必须是对象")

    overwrite = _as_bool(payload.get("overwrite")) or _as_bool(raw_opts.get("overwrite"))

    to_fmt = payload.get("toFormat") or raw_opts.get("toFormat")
    from_fmt = payload.get("fromFormat") or raw_opts.get("fromFormat")
    if to_fmt in ("", "auto", None):
        to_fmt = None
    else:
        to_fmt = normalize_format(to_fmt)
        if to_fmt not in HANDLERS or not HANDLERS[to_fmt].can_write:
            raise ValueError(f"不支持写出到格式: {to_fmt}")
    if from_fmt in ("", "auto", None):
        from_fmt = None
    else:
        from_fmt = normalize_format(from_fmt)
        if from_fmt not in HANDLERS:
            raise ValueError(f"不支持的输入格式: {from_fmt}")

    options: dict = {}

    def _opt_fps():
        v = raw_opts.get("fps")
        if v in (None, ""):
            return None
        try:
            val = float(str(v).replace(",", "."))
        except ValueError:
            raise ValueError("fps 必须是数字，例如 29.97 或 25")
        if not (1 <= val <= 240):
            raise ValueError("fps 超出合理范围 (1–240)")
        return val

    def _opt_xml_source():
        v = str(raw_opts.get("xmlSource") or raw_opts.get("xml_source") or "auto").strip().lower()
        if v not in XML_SOURCE_CHOICES:
            raise ValueError("xmlSource 只能是 auto / premiere / resolve / fcp7 / fcpx")
        return v

    if kind == "convert":
        if to_fmt is None:
            suffix = Path(name).suffix if name else input_path.suffix
            to_fmt = format_for_suffix(suffix or "")
            if to_fmt is None:
                raise ValueError("请选择输出格式，或把输出文件名写成带扩展名的形式（如 out.otio / out.fcpxml / out.xml）")
            if not HANDLERS[to_fmt].can_write:
                raise ValueError(f"格式 {to_fmt} 不支持写出")
        ext = HANDLERS[to_fmt].extensions[0]
        if not name:
            name = input_path.stem + ext
        elif not Path(name).suffix:
            name += ext
        if not name:
            raise ValueError("输出文件名无效")
        output = out_dir / name
        if output.resolve() == input_path:
            raise ValueError("输出路径与输入文件相同，请修改文件名或输出地址")
        if output.exists() and not overwrite:
            output = _unique_path(output)

        fcpxml_version = str(raw_opts.get("fcpxmlVersion") or raw_opts.get("fcpxml_version") or "1.7").strip()
        if fcpxml_version not in ("1.7", "1.8", "1.9", "1.10", "1.11"):
            raise ValueError("fcpxmlVersion 只能是 1.7–1.11")
        options["fcpxml_version"] = fcpxml_version

        template = str(raw_opts.get("templateDrp") or raw_opts.get("template_drp") or "").strip().strip('"')
        if template:
            tp = Path(template).expanduser()
            if not tp.is_absolute():
                tp = Path.cwd() / tp
            if not tp.is_file():
                raise ValueError(f"模板 DRP 不存在: {tp}")
            options["template_drp"] = str(tp.resolve())
        if to_fmt in ("drp", "dra") and not options.get("template_drp"):
            raise ValueError(f"写出 .{to_fmt} 必须提供模板 DRP 文件（工程专有数据无法凭空构造）")

        base_dir = str(raw_opts.get("baseDir") or raw_opts.get("base_dir") or "").strip().strip('"')
        if base_dir:
            options["base_dir"] = base_dir
        # 封包（.otioz 的 media/、.dra 的 MediaFiles/）：默认开启，显式传 false 才关闭
        if "copyMedia" in raw_opts:
            copy_val = _as_bool(raw_opts.get("copyMedia"))
        elif "copy_media" in raw_opts:
            copy_val = _as_bool(raw_opts.get("copy_media"))
        else:
            copy_val = None
        if copy_val is None:
            copy_val = to_fmt in ("otioz", "dra")
        options["copy_media"] = bool(copy_val)
        # 剪映优化（OTIOZ 专属）：默认勾选；不勾选则按 OTIOZ 官方公开标准应转尽转
        if "jianyingOptimize" in raw_opts:
            jy_val = _as_bool(raw_opts.get("jianyingOptimize"))
        elif "jianying" in raw_opts:
            jy_val = _as_bool(raw_opts.get("jianying"))
        elif "noJianying" in raw_opts:
            jy_val = not _as_bool(raw_opts.get("noJianying"))
        else:
            jy_val = True
        options["jianying"] = bool(jy_val)
        # 素材重链：额外搜索目录 + 弹窗里用户确认的 {原媒体标识: 本地路径}
        dirs = raw_opts.get("relinkDirs") or raw_opts.get("relink_dirs") or []
        if isinstance(dirs, str):
            dirs = [d for d in re.split(r"[\r\n;]+", dirs) if d.strip()]
        clean_dirs = []
        for d in dirs:
            s = str(d or "").strip().strip('"')
            if s:
                clean_dirs.append(str(Path(s).expanduser().resolve()))
        if clean_dirs:
            options["relink_dirs"] = clean_dirs
        mm = raw_opts.get("mediaMap") or raw_opts.get("media_map") or {}
        if isinstance(mm, dict):
            clean_map = {}
            for k, v in mm.items():
                k2, v2 = str(k or "").strip(), str(v or "").strip().strip('"')
                if k2 and v2:
                    clean_map[k2] = v2
            if clean_map:
                options["media_map"] = clean_map
        options["relink_weak"] = _as_bool(raw_opts.get("relinkWeak") or raw_opts.get("relink_weak"))
        # 时间线选择（统一）：all / 逗号序号 / 列表；兼容旧字段 jypackTimeline
        tl_raw = payload.get("timelines", raw_opts.get("timelines"))
        if tl_raw in (None, "", "auto"):
            tl_raw = raw_opts.get("jypackTimeline", raw_opts.get("jypack_timeline"))
        if tl_raw in (None, ""):
            tl_raw = 0
        selected = [0]
        multi = False
        try:
            from ..formats.timelines import list_timelines, parse_selection
            tls = list_timelines(input_path)
            idxs = parse_selection(tl_raw, len(tls)) if tls else [0]
        except ValueError:
            raise
        except Exception:
            idxs = [0]
        selected = idxs
        multi = len(idxs) > 1
        if multi:
            dir_name = Path(name).stem + "_timelines"
            base_dir = (out_dir / dir_name).resolve()
            options["timelines"] = ",".join(str(i) for i in idxs)
            output = base_dir / name
            if output.exists() and overwrite:
                pass
        else:
            options["timelines"] = str(idxs[0])
        options["jypack_extract_media"] = _as_bool(
            raw_opts.get("jypackExtractMedia") or raw_opts.get("jypack_extract_media"))
        df = raw_opts.get("dropFrame")
        if df is None:
            df = raw_opts.get("drop_frame")
        if df in ("df", "drop", True, "true", "True"):
            options["drop_frame"] = True
        elif df in ("ndf", "non-drop", False, "false", "False"):
            options["drop_frame"] = False
        fps = _opt_fps()
        if fps is not None:
            options["fps"] = fps
        options["timeline_index"] = int(raw_opts.get("timelineIndex") or raw_opts.get("timeline_index") or 0)
        options["xml_source"] = _opt_xml_source()

    elif kind == "extract":
        if not name:
            name = input_path.stem + "_extracted"
        output = out_dir / name
        if output.exists() and not overwrite:
            output = _unique_path(output)
        options["no_media"] = _as_bool(raw_opts.get("noMedia") or raw_opts.get("no_media"))

    else:  # inspect
        if not name:
            name = input_path.stem + "_inspect.json"
        elif not Path(name).suffix:
            name += ".json"
        output = out_dir / name
        if output.exists() and not overwrite:
            output = _unique_path(output)
        fps = _opt_fps()
        if fps is not None:
            options["fps"] = fps
        ti = raw_opts.get("timelineIndex") or raw_opts.get("timeline_index") or 0
        tl_sel = payload.get("timelines", raw_opts.get("timelines"))
        if tl_sel not in (None, "", "all", "auto"):
            try:
                vals = tl_sel if isinstance(tl_sel, list) else str(tl_sel).split(",")
                ti = int(vals[0])
            except (TypeError, ValueError):
                pass
        options["timeline_index"] = int(ti or 0)
        options["xml_source"] = _opt_xml_source()

    return {
        "kind": kind,
        "input": str(input_path),
        "output": str(output),
        "to_format": to_fmt,
        "from_format": from_fmt,
        "options": options,
        "overwrite": overwrite,
        "output_is_dir": (bool(multi) or to_fmt == "dra") if kind == "convert" else False,
    }


def build_command(spec: dict) -> list[str]:
    """把 spec 变成 Timerliner CLI 子进程命令。"""
    o = spec.get("options") or {}
    base = [sys.executable, "-m", "timerliner"]
    common: list[str] = []
    if o.get("fps") is not None:
        common += ["--fps", str(o["fps"])]
    if o.get("timeline_index"):
        common += ["--timeline-index", str(o["timeline_index"])]
    if o.get("xml_source") and o["xml_source"] != "auto":
        common += ["--xml-source", o["xml_source"]]

    kind = spec["kind"]
    if kind == "convert":
        cmd = base + ["convert", spec["input"], spec["output"]]
        if spec.get("from_format"):
            cmd += ["--from", spec["from_format"]]
        if spec.get("to_format"):
            cmd += ["--to", spec["to_format"]]
        if o.get("fcpxml_version"):
            cmd += ["--fcpxml-version", o["fcpxml_version"]]
        if o.get("template_drp"):
            cmd += ["--template-drp", o["template_drp"]]
        if o.get("copy_media"):
            cmd += ["--copy-media"]
        elif spec.get("to_format") in ("otioz", "dra"):
            cmd += ["--no-copy-media"]
        if o.get("jianying") is False:
            cmd += ["--no-jianying"]
        for d in o.get("relink_dirs") or []:
            cmd += ["--relink-dir", str(d)]
        if o.get("media_map"):
            cmd += ["--media-map", json.dumps(o["media_map"], ensure_ascii=False)]
        if o.get("relink_weak"):
            cmd += ["--relink-weak"]
        if o.get("jypack_extract_media"):
            cmd += ["--extract-media"]
        if o.get("timelines") not in (None, "", 0, "0"):
            cmd += ["--timelines", str(o["timelines"])]
        if o.get("base_dir"):
            cmd += ["--base-dir", o["base_dir"]]
        if o.get("drop_frame") is True:
            cmd += ["--drop-frame"]
        elif o.get("drop_frame") is False:
            cmd += ["--no-drop-frame"]
        cmd += common + ["--json"]
        return cmd

    if kind == "extract":
        cmd = base + ["jypack", "extract", spec["input"], spec["output"]]
        if o.get("no_media"):
            cmd += ["--no-media"]
        return cmd

    cmd = base + ["inspect", spec["input"]]
    if spec.get("from_format"):
        cmd += ["--from", spec["from_format"]]
    cmd += common
    return cmd


# ---------------------------------------------------------------------------
# 任务队列
# ---------------------------------------------------------------------------

class TaskManager:
    def __init__(self, data_dir: Path, cwd: Path | None = None):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.tasks_file = self.data_dir / "tasks.json"
        self.cwd = Path(cwd or Path.cwd())
        self._lock = threading.RLock()
        self._cv = threading.Condition(self._lock)
        self._tasks: dict[str, dict] = {}
        self._queue: deque[str] = deque()
        self._procs: dict[str, subprocess.Popen] = {}
        self._stopping = False
        self._load()
        self._worker = threading.Thread(target=self._loop, daemon=True, name="timerliner-worker")
        self._worker.start()

    # ---- 持久化 ----
    def _load(self):
        if not self.tasks_file.is_file():
            return
        try:
            data = json.loads(self.tasks_file.read_text(encoding="utf-8"))
        except Exception:
            return
        changed = False
        for task in data.get("tasks", []):
            if not isinstance(task, dict) or not task.get("id"):
                continue
            if task.get("status") in ("queued", "running"):
                task["status"] = "interrupted"
                task["error"] = "服务上次退出或重启，任务被中断"
                task["finished_at"] = task.get("finished_at") or time.time()
                changed = True
            self._tasks[task["id"]] = task
        if changed:
            self._save()

    def _save(self):
        try:
            payload = {"version": 1, "saved_at": time.time(), "tasks": list(self._tasks.values())}
            tmp = self.tasks_file.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.tasks_file)
        except Exception:
            traceback.print_exc()

    # ---- 对外接口 ----
    def _public(self, task: dict, detail: bool = False) -> dict:
        out = {k: v for k, v in task.items() if k not in ("spec", "log")}
        out["has_log"] = bool(task.get("log"))
        if detail:
            out["log"] = task.get("log", "")
            out["spec"] = task.get("spec")
        return out

    def list(self) -> list[dict]:
        with self._lock:
            tasks = sorted(self._tasks.values(), key=lambda t: t.get("created_at", 0), reverse=True)
            return [self._public(t) for t in tasks]

    def get(self, task_id: str, detail: bool = True) -> dict | None:
        with self._lock:
            t = self._tasks.get(task_id)
            return self._public(t, detail) if t else None

    def counts(self) -> dict:
        with self._lock:
            c = {"total": len(self._tasks), "queued": 0, "running": 0, "succeeded": 0,
                 "failed": 0, "cancelled": 0, "interrupted": 0}
            for t in self._tasks.values():
                st = t.get("status", "")
                if st in c:
                    c[st] += 1
            return c

    def submit(self, spec: dict) -> dict:
        now = time.time()
        task = {
            "id": "t-" + uuid.uuid4().hex[:10],
            "kind": spec["kind"],
            "status": "queued",
            "input": spec["input"],
            "output": spec["output"],
            "to_format": spec.get("to_format"),
            "from_format": spec.get("from_format"),
            "options": spec.get("options") or {},
            "overwrite": bool(spec.get("overwrite")),
            "created_at": now,
            "started_at": None,
            "finished_at": None,
            "returncode": None,
            "error": "",
            "log": "",
            "output_exists": False,
            "output_size": None,
            "spec": spec,
        }
        with self._cv:
            self._tasks[task["id"]] = task
            self._queue.append(task["id"])
            self._cv.notify_all()
            self._save()
            return self._public(task)

    def retry(self, task_id: str) -> dict:
        with self._lock:
            old = self._tasks.get(task_id)
            if not old:
                raise KeyError("任务不存在")
            spec = dict(old.get("spec") or {})
            if not spec:
                raise ValueError("该任务缺少原始参数，无法重试")
        return self.submit(spec)

    def cancel(self, task_id: str) -> dict:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                raise KeyError("任务不存在")
            st = task.get("status")
            if st == "queued":
                task["status"] = "cancelled"
                task["error"] = "用户取消（尚未执行）"
                task["finished_at"] = time.time()
                self._save()
                return self._public(task)
            if st == "running":
                task["status"] = "cancelled"
                task["error"] = "用户取消"
                task["finished_at"] = time.time()
                proc = self._procs.get(task_id)
                self._append_log(task_id, "[timerliner-ui] 收到取消请求，正在终止子进程…")
                self._save()
                if proc is not None:
                    self._terminate(proc)
                return self._public(task)
            raise ValueError("任务已结束，不能取消")

    def remove(self, task_id: str) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                raise KeyError("任务不存在")
            if task.get("status") not in FINISHED_STATUSES:
                raise ValueError("只能删除已结束的任务")
            self._tasks.pop(task_id, None)
            self._save()

    def clear_finished(self) -> int:
        with self._lock:
            ids = [k for k, t in self._tasks.items() if t.get("status") in FINISHED_STATUSES]
            for k in ids:
                self._tasks.pop(k, None)
            self._save()
            return len(ids)

    def stop(self, reason: str = "服务停止或重启，任务被中断") -> None:
        with self._cv:
            self._stopping = True
            now = time.time()
            for task in self._tasks.values():
                if task.get("status") == "queued":
                    task["status"] = "interrupted"
                    task["error"] = reason
                    task["finished_at"] = now
            for task_id, proc in list(self._procs.items()):
                task = self._tasks.get(task_id)
                if task is not None and task.get("status") == "running":
                    task["status"] = "interrupted"
                    task["error"] = reason
                    task["finished_at"] = now
                self._terminate(proc)
            self._save()
            self._cv.notify_all()

    # ---- 内部 ----
    @staticmethod
    def _terminate(proc: subprocess.Popen):
        try:
            if proc.poll() is None:
                proc.terminate()
        except Exception:
            pass

        def _killer():
            time.sleep(3)
            try:
                if proc.poll() is None:
                    proc.kill()
            except Exception:
                pass

        threading.Thread(target=_killer, daemon=True).start()

    def _child_env(self) -> dict:
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        existing = env.get("PYTHONPATH", "")
        parts = [p for p in existing.split(os.pathsep) if p]
        root = str(PROJECT_ROOT / "src")
        if root not in parts:
            env["PYTHONPATH"] = root + (os.pathsep + existing if existing else "")
        return env

    def _append_log(self, task_id: str, text: str):
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return
            if text:
                task["log"] = (task.get("log", "") + text + "\n")[-MAX_LOG_CHARS:]

    def _finish(self, task_id: str, status: str, returncode: int | None = None, error: str = ""):
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return
            task["status"] = status
            task["returncode"] = returncode
            task["finished_at"] = time.time()
            if error:
                task["error"] = error[:500]
            out = Path(task["output"])
            is_dir = bool((task.get("spec") or {}).get("output_is_dir"))
            if is_dir:
                _d = out if out.is_dir() else (out.parent if out.suffix else out)
                task["output_exists"] = _d.is_dir() and any(_d.glob("*"))
                task["output_size"] = None
            else:
                task["output_exists"] = out.exists()
                try:
                    task["output_size"] = out.stat().st_size if out.exists() and out.is_file() else None
                except OSError:
                    task["output_size"] = None
            if task.get("outputs"):
                task["output_exists"] = True
            self._save()

    def _loop(self):
        while True:
            with self._cv:
                while not self._queue and not self._stopping:
                    self._cv.wait(1.0)
                if self._stopping:
                    return
                task_id = self._queue.popleft()
                task = self._tasks.get(task_id)
                if task is None or task.get("status") != "queued":
                    continue
                task["status"] = "running"
                task["started_at"] = time.time()
            try:
                self._execute(task_id)
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                self._append_log(task_id, f"[timerliner-ui] 内部错误: {exc}")
                self._finish(task_id, "failed", error=f"内部错误: {exc}")

    def _execute(self, task_id: str):
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return
            spec = dict(task["spec"])
        cmd = build_command(spec)
        self._append_log(task_id, "$ " + subprocess.list2cmdline(cmd))
        env = self._child_env()

        if spec["kind"] == "inspect":
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                               env=env, cwd=str(self.cwd))
            if r.returncode != 0:
                self._append_log(task_id, (r.stderr or r.stdout or "").strip()[-4000:])
                tail = (r.stderr or r.stdout or "inspect 失败").strip().splitlines()
                self._finish(task_id, "failed", r.returncode, tail[-1] if tail else "inspect 失败")
                return
            out = Path(spec["output"])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(r.stdout, encoding="utf-8")
            self._append_log(task_id, r.stdout.strip()[:8000])
            self._append_log(task_id, f"已写入: {out}")
            self._finish(task_id, "succeeded", 0)
            return

        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace", bufsize=1,
                                env=env, cwd=str(self.cwd))
        with self._lock:
            self._procs[task_id] = proc
            if self._tasks.get(task_id, {}).get("status") == "cancelled":
                self._terminate(proc)
        last_save = time.time()
        last_lines: list[str] = []
        stdout_all: list[str] = []
        try:
            for line in proc.stdout:  # type: ignore[union-attr]
                line = line.rstrip("\r\n")
                self._append_log(task_id, line)
                stdout_all.append(line)
                if line.strip():
                    last_lines.append(line.strip())
                    last_lines = last_lines[-5:]
                if time.time() - last_save >= 1.0:
                    self._save()
                    last_save = time.time()
            rc = proc.wait()
        finally:
            with self._lock:
                self._procs.pop(task_id, None)

        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return
            if task.get("status") in ("cancelled", "interrupted"):
                task["returncode"] = rc
                task["finished_at"] = task.get("finished_at") or time.time()
                self._save()
                return
        if rc == 0:
            out = Path(spec["output"])
            is_dir = bool(spec.get("output_is_dir"))
            if spec["kind"] == "convert":
                d = out if out.is_dir() else (out.parent if (is_dir and out.suffix) else out)
                if is_dir and not (d.exists() and any(d.glob("*"))):
                    self._finish(task_id, "failed", 0, "命令成功但输出目录为空")
                    return
                if not is_dir and not out.exists():
                    self._finish(task_id, "failed", 0, "命令成功但输出文件不存在")
                    return
            # 解析 CLI 的 --json 摘要，记录多时间线输出列表
            outputs = []
            text = "\n".join(stdout_all).strip()
            if text:
                start = text.find("{")
                if start >= 0:
                    try:
                        obj = json.loads(text[start:])
                        for item in obj.get("outputs") or []:
                            if item.get("output"):
                                outputs.append(item["output"])
                        if not outputs and obj.get("output"):
                            outputs = [obj["output"]]
                    except Exception:
                        outputs = []
            if outputs:
                with self._lock:
                    t = self._tasks.get(task_id)
                    if t is not None:
                        t["outputs"] = outputs
                        self._save()
            self._append_log(task_id, f"任务完成，输出: {out}")
            self._finish(task_id, "succeeded", 0)
        else:
            err = last_lines[-1] if last_lines else f"退出码 {rc}"
            self._finish(task_id, "failed", rc, err)


def _plain(obj):
    if hasattr(obj, "items") and hasattr(obj, "keys"):
        return {str(k): _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    return str(obj)


def preview_file(path, xml_source: str = "auto", timeline_index: int = 0) -> dict:
    """快速预览输入文件解析结果（不写文件）。"""
    from ..formats import jianying
    import opentimelineio as otio

    p = Path(path)
    fmt = detect_format(p)
    if fmt in ("jypack", "draft"):
        info = jianying.inspect_jypack(p)
        tls = info.get("timelines") or []
        return {
            "ok": True, "format": fmt, "path": str(p),
            "timelines": [{"index": t.get("index"), "name": t.get("name")} for t in tls[:20]],
            "timeline_count": len(tls),
            "has_media": bool((info.get("container") or {}).get("has_media")),
        }
    opts = Options(xml_source=str(xml_source or "auto").lower(), timeline_index=int(timeline_index or 0))
    tl = read_timeline(p, None, opts)
    clips = 0
    transitions = 0
    effects = 0
    for tr in tl.tracks:
        for it in tr:
            if isinstance(it, otio.schema.Clip):
                clips += 1
                effects += len(getattr(it, "effects", None) or [])
            elif isinstance(it, otio.schema.Transition):
                transitions += 1
    rate = tl.metadata.get("otio_bridge", {}).get("rate") or ""
    rate_val = 0.0
    try:
        if "/" in str(rate):
            a, b = str(rate).split("/", 1)
            rate_val = float(a) / float(b) if float(b) else 0.0
        elif rate:
            rate_val = float(rate)
    except (TypeError, ValueError, ZeroDivisionError):
        rate_val = 0.0
    ob = tl.metadata.get("otio_bridge") or {}
    report = None
    for key in ("xmeml_import", "fcpxml_import", "prproj_import"):
        if hasattr(ob, "get") and ob.get(key):
            report = _plain(ob[key])
            break
    out = {
        "ok": True, "format": fmt, "path": str(p),
        "name": tl.name or "",
        "rate": round(rate_val, 3),
        "track_count": len(tl.tracks),
        "clip_count": clips,
        "transition_count": transitions,
        "effect_count": effects,
        "source_app": _plain(tl.metadata.get("source_app") or {}) or None,
        "report": report,
    }
    return out


# ---------------------------------------------------------------------------
# 文件浏览
# ---------------------------------------------------------------------------

def browse(path_str: str | None) -> dict:
    drives: list[str] = []
    if os.name == "nt":
        drives = [f"{chr(c)}:\\" for c in range(65, 91) if os.path.exists(f"{chr(c)}:\\")]
    if not path_str:
        if os.name == "nt":
            return {"path": "", "parent": None, "drives": drives, "dirs": [], "files": []}
        path_str = "/"
    p = Path(path_str).expanduser()
    if not p.exists():
        raise ValueError(f"路径不存在: {p}")
    if not p.is_dir():
        p = p.parent
    p = p.resolve()
    dirs, files = [], []
    try:
        entries = sorted(p.iterdir(), key=lambda x: x.name.lower())
    except PermissionError:
        raise ValueError(f"没有权限读取: {p}")
    for e in entries:
        if e.name.startswith("."):
            continue
        try:
            if e.is_dir():
                dirs.append({"name": e.name, "path": str(e)})
            elif e.is_file():
                st = e.stat()
                files.append({"name": e.name, "path": str(e), "size": st.st_size, "ext": e.suffix.lower()})
        except OSError:
            continue
    parent = str(p.parent) if str(p.parent) != str(p) else None
    return {"path": str(p), "parent": parent, "drives": drives,
            "dirs": dirs[:500], "files": files[:2000],
            "truncated": len(dirs) > 500 or len(files) > 2000}


# ---------------------------------------------------------------------------
# 媒体缩略图（ffmpeg 抽帧 / 音频波形，带磁盘缓存）
# ---------------------------------------------------------------------------

THUMB_MIN_WIDTH = 48
THUMB_MAX_WIDTH = 1280
THUMB_CACHE_MAX = 3000
_THUMB_LOCKS: dict[str, threading.Lock] = {}
_THUMB_LOCKS_GUARD = threading.Lock()


def _ffmpeg() -> str | None:
    return shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")


def _thumb_lock(key: str) -> threading.Lock:
    with _THUMB_LOCKS_GUARD:
        lock = _THUMB_LOCKS.get(key)
        if lock is None:
            lock = _THUMB_LOCKS[key] = threading.Lock()
        return lock


def _ffmpeg_image(args: list[str], timeout: float = 40.0) -> bytes | None:
    exe = _ffmpeg()
    if not exe:
        return None
    cmd = [exe, "-v", "error", "-nostdin", "-hide_banner"] + args
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except Exception:  # noqa: BLE001
        return None
    if r.returncode != 0 or not r.stdout:
        return None
    return r.stdout


def _prune_thumb_cache(cache_dir: Path) -> None:
    try:
        files = [f for f in cache_dir.iterdir() if f.is_file() and f.suffix in (".jpg", ".png")]
    except OSError:
        return
    if len(files) <= THUMB_CACHE_MAX:
        return
    try:
        files.sort(key=lambda f: f.stat().st_mtime)
    except OSError:
        return
    for f in files[: max(1, len(files) - THUMB_CACHE_MAX // 2)]:
        try:
            f.unlink()
        except OSError:
            continue


def media_thumb(path, width: int, cache_dir: Path, seek: float | None = None) -> tuple[bytes, str]:
    """生成（或读缓存）素材缩略图，返回 (图片字节, content-type)。

    视频 / 图片抽一帧（默认取 25% 处、最多 5 秒；``seek`` 可指定秒数），音频画波形。
    缺 ffmpeg、不是媒体文件、抽帧失败时抛 ValueError，由路由转成 4xx。
    """
    from ..media_resolve import AUDIO_EXTS, IMAGE_EXTS, VIDEO_EXTS, probe_media

    p = Path(path)
    if not p.is_file():
        raise ValueError(f"文件不存在: {p}")
    ext = p.suffix.lower()
    if ext in AUDIO_EXTS:
        kind = "audio"
    elif ext in IMAGE_EXTS:
        kind = "image"
    elif ext in VIDEO_EXTS:
        kind = "video"
    else:
        raise ValueError("不是媒体文件，无法生成缩略图")
    if not _ffmpeg():
        raise ValueError("未找到 ffmpeg，无法生成缩略图")
    try:
        width = int(width or 320)
    except (TypeError, ValueError):
        width = 320
    width = max(THUMB_MIN_WIDTH, min(THUMB_MAX_WIDTH, width))
    try:
        st = p.stat()
    except OSError as exc:
        raise ValueError(f"无法读取文件: {exc}")

    t = 0.0
    if kind == "video":
        if seek is not None:
            try:
                t = max(0.0, float(seek))
            except (TypeError, ValueError):
                t = 0.0
        else:
            info = probe_media(p) or {}
            dur = info.get("duration")
            t = min(5.0, max(0.0, float(dur) * 0.25)) if dur else 0.0

    key_src = "|".join([str(p).lower(), str(st.st_size), str(st.st_mtime_ns),
                        str(width), kind, "%.3f" % t])
    key = hashlib.sha1(key_src.encode("utf-8", "replace")).hexdigest()
    out_ext = ".png" if kind == "audio" else ".jpg"
    ctype = "image/png" if kind == "audio" else "image/jpeg"
    cache_dir = Path(cache_dir)
    target = cache_dir / (key + out_ext)

    with _thumb_lock(key):
        if target.is_file():
            try:
                return target.read_bytes(), ctype
            except OSError:
                pass
        data = None
        if kind == "audio":
            height = max(32, int(round(width * 0.4 / 2)) * 2)
            data = _ffmpeg_image(["-t", "600", "-i", str(p), "-filter_complex",
                                  "[0:a]showwavespic=s=%dx%d:colors=0x4da3ff" % (width, height),
                                  "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"])
            if data is None:
                data = _ffmpeg_image(["-t", "600", "-i", str(p), "-filter_complex",
                                      "[0:a]showwavespic=s=%dx%d" % (width, height),
                                      "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"])
        elif kind == "image":
            data = _ffmpeg_image(["-i", str(p), "-frames:v", "1", "-vf", "scale=%d:-2" % width,
                                  "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "4", "-"])
        else:
            scale = "scale=%d:-2" % width
            data = _ffmpeg_image(["-ss", "%.3f" % t, "-i", str(p), "-frames:v", "1", "-vf", scale,
                                  "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "4", "-"])
            if data is None and t > 0:
                data = _ffmpeg_image(["-i", str(p), "-frames:v", "1", "-vf", scale,
                                      "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "4", "-"])
        if not data:
            raise ValueError("抽帧失败（ffmpeg 无法解码该文件）")
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = cache_dir / (key + out_ext + ".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, target)
            _prune_thumb_cache(cache_dir)
        except OSError:
            pass  # 缓存写不进去不影响本次返回
    return data, ctype


# ---------------------------------------------------------------------------
# 系统原生文件选择器（浏览按钮调用）
# ---------------------------------------------------------------------------

# 结果不走控制台：Windows PowerShell 5.1 的控制台输出编码常是 OEM(GBK)，
# 被 Python 按 UTF-8 读取会把中文路径解成乱码。改为写 UTF-8 临时文件。
_PICK_PS_PRELUDE = r"""
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)
try { [Console]::OutputEncoding = $utf8 } catch { }
function Write-PickResult([string]$text) {
  if ($env:OB_PICK_OUT) {
    [System.IO.File]::WriteAllText($env:OB_PICK_OUT, $text, $utf8)
  } else {
    [Console]::Out.Write($text)
  }
}
Add-Type -AssemblyName System.Windows.Forms
"""

_PICK_PS_FILE = _PICK_PS_PRELUDE + r"""
$dlg = New-Object System.Windows.Forms.OpenFileDialog
$dlg.Title = $env:OB_PICK_TITLE
$dlg.Filter = '时间线文件 (*.fcpxml;*.xml;*.otio;*.otioz;*.drp;*.drt;*.prproj;*.edl;*.edr;*.aaf;*.jypack)|*.fcpxml;*.xml;*.otio;*.otioz;*.drp;*.drt;*.prproj;*.edl;*.edr;*.aaf;*.jypack|所有文件 (*.*)|*.*'
if ($env:OB_PICK_START) { $dlg.InitialDirectory = $env:OB_PICK_START }
if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-PickResult $dlg.FileName } else { Write-PickResult '' }
"""

_PICK_PS_DIR = _PICK_PS_PRELUDE + r"""
$dlg = New-Object System.Windows.Forms.FolderBrowserDialog
$dlg.Description = $env:OB_PICK_TITLE
$dlg.ShowNewFolderButton = $true
if ($env:OB_PICK_START) { $dlg.SelectedPath = $env:OB_PICK_START }
if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-PickResult $dlg.SelectedPath } else { Write-PickResult '' }
"""


def _pick_with_powershell(mode: str, start: str, title: str) -> str | None:
    script = _PICK_PS_DIR if mode == "dir" else _PICK_PS_FILE
    env = os.environ.copy()
    env["OB_PICK_TITLE"] = title or ("选择文件夹" if mode == "dir" else "选择文件")
    env["OB_PICK_START"] = start or ""
    tmp_dir = tempfile.mkdtemp(prefix="timerliner_pick_")
    result_file = os.path.join(tmp_dir, "result.txt")
    env["OB_PICK_OUT"] = result_file
    kw = dict(capture_output=True, text=True, encoding="utf-8", errors="replace",
              env=env, timeout=600)
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", script], **kw)
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or "").strip()[-500:] or "PowerShell 对话框失败")
        text = ""
        if os.path.isfile(result_file):
            with open(result_file, "r", encoding="utf-8-sig", errors="replace") as fh:
                text = fh.read()
        if not text:
            text = proc.stdout or ""
        return text.strip().strip('"') or ""
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _applescript_str(text: str) -> str:
    return '"' + str(text or "").replace("\\", "\\\\").replace('"', '\\"') + '"'


def _pick_with_osascript(mode: str, start: str, title: str) -> str | None:
    """macOS 原生文件 / 文件夹选择器（osascript）。用户取消返回空串。"""
    prompt = _applescript_str(title or ("选择文件夹" if mode == "dir" else "选择文件"))
    kind = "choose folder" if mode == "dir" else "choose file"
    default = ""
    if start:
        try:
            sp = Path(start)
            if mode != "dir" and sp.is_file():
                sp = sp.parent
            if sp.is_dir():
                default = f" default location (POSIX file {_applescript_str(str(sp))})"
        except OSError:
            default = ""
    script = f"POSIX path of ({kind} with prompt {prompt}{default})"
    proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=600)
    if proc.returncode != 0:
        err = (proc.stderr or "").strip()
        if "User canceled" in err or "-128" in err:
            return ""
        raise RuntimeError(err[-500:] or "osascript 对话框失败")
    out = (proc.stdout or "").strip()
    if len(out) > 1 and out.endswith("/"):
        out = out.rstrip("/") or "/"
    return out


def _pick_with_tkinter(mode: str, start: str, title: str) -> str | None:
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
    except Exception:
        pass
    try:
        if mode == "dir":
            p = filedialog.askdirectory(title=title or "选择文件夹", initialdir=start or None)
        else:
            p = filedialog.askopenfilename(title=title or "选择文件", initialdir=start or None)
    finally:
        try:
            root.destroy()
        except Exception:
            pass
    return p or ""


def pick_path(mode: str = "file", start: str = "", title: str = "") -> dict:
    """调用系统原生文件/文件夹选择器。返回 {path, cancelled, fallback, native?}。

    fallback=True 表示原生对话框不可用，前端应退回网页内目录浏览。
    """
    stub = os.environ.get("OTIO_BRIDGE_PICK_STUB")
    if stub:
        return {"path": stub, "cancelled": False, "fallback": False, "native": False}
    mode = "dir" if str(mode).lower() in ("dir", "folder", "directory") else "file"
    start = str(start or "").strip().strip('"')
    if start and not Path(start).exists():
        parent = Path(start).parent
        start = str(parent) if parent.exists() else ""
    if start and Path(start).is_file():
        start = str(Path(start).parent)

    errors = []
    if os.name == "nt":
        try:
            p = _pick_with_powershell(mode, start, title)
            if p is not None:
                return {"path": p, "cancelled": not bool(p), "fallback": False, "native": True}
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))
    elif sys.platform == "darwin":
        try:
            p = _pick_with_osascript(mode, start, title)
            if p is not None:
                return {"path": p, "cancelled": not bool(p), "fallback": False, "native": True}
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))
    try:
        p = _pick_with_tkinter(mode, start, title)
        return {"path": p, "cancelled": not bool(p), "fallback": False, "native": True}
    except Exception as exc:  # noqa: BLE001
        errors.append(str(exc))
    return {"path": "", "cancelled": True, "fallback": True,
            "error": "无法打开系统文件选择器: " + "; ".join(errors[-2:])}


# ---------------------------------------------------------------------------
# Web 应用与 HTTP 处理
# ---------------------------------------------------------------------------

class WebApp:
    def __init__(self, host: str, port: int, data_dir: Path, manager: TaskManager):
        self.host = host
        self.port = port
        self.data_dir = Path(data_dir)
        self.manager = manager
        self.started_at = time.time()
        self.cwd = Path.cwd()
        self.restart_lock = threading.Lock()
        self.restarting = False

    def spawn_successor(self) -> int:
        cmd = [sys.executable, "-m", "timerliner.web",
               "--host", self.host, "--port", str(self.port),
               "--data-dir", str(self.data_dir), "--no-browser"]
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        parts = [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]
        root = str(PROJECT_ROOT / "src")
        if root not in parts:
            env["PYTHONPATH"] = root + (os.pathsep + env.get("PYTHONPATH", "") if env.get("PYTHONPATH") else "")
        kwargs: dict = dict(cwd=str(self.cwd), env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **kwargs)
        return proc.pid

    def schedule_stop(self, server: "HttpServer", delay: float = 0.5):
        def _stop():
            time.sleep(delay)
            try:
                self.manager.stop()
            except Exception:
                traceback.print_exc()
            time.sleep(0.1)
            server.shutdown()

        threading.Thread(target=_stop, daemon=True, name="timerliner-stop").start()


class HttpServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, app: WebApp):
        super().__init__(addr, RequestHandler)
        self.app = app


class RequestHandler(BaseHTTPRequestHandler):
    server_version = "timerliner-ui/" + __version__
    protocol_version = "HTTP/1.1"

    # ---- 基础 ----
    def log_message(self, fmt, *args):  # 安静一点
        if os.environ.get("OTIO_BRIDGE_UI_DEBUG"):
            super().log_message(fmt, *args)

    @property
    def app(self) -> WebApp:
        return self.server.app  # type: ignore[attr-defined]

    def _send_bytes(self, data: bytes, status: int, ctype: str, cache: str = "no-store"):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_json(self, obj, status: int = 200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(body, status, "application/json; charset=utf-8")

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length > 0 else b""
        if not raw:
            return {}
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"请求体不是合法 JSON: {exc}")
        if not isinstance(obj, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return obj

    # ---- 路由 ----
    def do_GET(self):
        try:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            qs = parse_qs(parsed.query)
            if path in ("/", "/index.html"):
                return self._serve_static("index.html")
            if path.startswith("/static/"):
                return self._serve_static(path[len("/static/"):])
            if path == "/api/health":
                return self._send_json(self._health())
            if path == "/api/formats":
                return self._send_json(self._formats())
            if path == "/api/tasks":
                return self._send_json({"tasks": self.app.manager.list(), "counts": self.app.manager.counts()})
            if path.startswith("/api/tasks/"):
                parts = path.split("/")
                # /api/tasks/<id>
                if len(parts) == 4:
                    task = self.app.manager.get(parts[3])
                    if not task:
                        return self._send_json({"error": "任务不存在"}, 404)
                    return self._send_json({"task": task})
            if path == "/api/browse":
                p = (qs.get("path") or [""])[0]
                return self._send_json(browse(p))
            if path == "/api/detect":
                p = (qs.get("path") or [""])[0].strip().strip('"')
                if not p:
                    return self._send_json({"error": "缺少 path 参数"}, 400)
                pp = Path(p).expanduser()
                if not pp.is_absolute():
                    pp = Path.cwd() / pp
                if not pp.exists():
                    return self._send_json({"error": f"文件/目录不存在: {pp}"}, 400)
                try:
                    return self._send_json(detect_file(pp))
                except ValueError as exc:
                    return self._send_json({"error": str(exc)}, 400)
            if path == "/api/preview":
                p = (qs.get("path") or [""])[0].strip().strip('"')
                if not p:
                    return self._send_json({"error": "缺少 path 参数"}, 400)
                pp = Path(p).expanduser()
                if not pp.is_absolute():
                    pp = Path.cwd() / pp
                if not pp.exists():
                    return self._send_json({"error": f"文件/目录不存在: {pp}"}, 400)
                xml_src = (qs.get("xmlSource") or ["auto"])[0]
                try:
                    return self._send_json(self._preview(pp, xml_src, qs))
                except Exception as exc:  # noqa: BLE001
                    return self._send_json({"error": str(exc)}, 400)
            if path == "/api/timelines":
                p = (qs.get("path") or [""])[0].strip().strip('"')
                if not p:
                    return self._send_json({"error": "缺少 path 参数"}, 400)
                pp = Path(p).expanduser()
                if not pp.is_absolute():
                    pp = Path.cwd() / pp
                if not pp.exists():
                    return self._send_json({"error": f"文件/目录不存在: {pp}"}, 400)
                from ..formats.timelines import list_timelines
                try:
                    fmt = detect_format(pp)
                    items = list_timelines(pp, fmt)
                except ValueError as exc:
                    return self._send_json({"error": str(exc)}, 400)
                except Exception as exc:  # noqa: BLE001
                    return self._send_json({"error": f"读取时间线列表失败: {exc}"}, 400)
                return self._send_json({"ok": True, "path": str(pp.resolve()), "format": fmt,
                                        "count": len(items), "timelines": items})
            if path == "/api/media/plan":
                p = (qs.get("path") or [""])[0].strip().strip('"')
                if not p:
                    return self._send_json({"error": "缺少 path 参数"}, 400)
                pp = Path(p).expanduser()
                if not pp.is_absolute():
                    pp = Path.cwd() / pp
                if not pp.exists():
                    return self._send_json({"error": f"文件/目录不存在: {pp}"}, 400)
                try:
                    fmt = detect_format(pp)
                except Exception:
                    fmt = None
                xml_src = (qs.get("xmlSource") or ["auto"])[0]
                fps_val = None
                fps_raw = (qs.get("fps") or [""])[0].strip()
                if fps_raw:
                    try:
                        fps_val = float(fps_raw)
                    except ValueError:
                        fps_val = None
                from ..formats.timelines import list_timelines, parse_selection
                try:
                    tls = list_timelines(pp, fmt)
                    sel = (qs.get("timelines") or ["0"])[0]
                    idxs = parse_selection(sel, len(tls)) if tls else [0]
                except ValueError as exc:
                    return self._send_json({"error": str(exc)}, 400)
                except Exception:
                    idxs = [0]
                relink_dirs = [d for d in (qs.get("relinkDir") or []) if str(d).strip()]
                opts = Options(fps=fps_val, xml_source=str(xml_src or "auto").lower(),
                               timeline_index=(idxs[0] if idxs else 0),
                               relink_dirs=relink_dirs)
                from ..media_resolve import plan_for_input
                try:
                    plan = plan_for_input(pp, fmt, idxs, opts, relink_dirs)
                except Exception as exc:  # noqa: BLE001
                    return self._send_json({"error": f"素材计划失败: {exc}"}, 400)
                return self._send_json(plan)
            if path == "/api/media/thumb":
                p = (qs.get("path") or [""])[0].strip().strip('"')
                if not p:
                    return self._send_json({"error": "缺少 path 参数"}, 400)
                if not _ffmpeg():
                    return self._send_json({"error": "未找到 ffmpeg，无法生成缩略图"}, 503)
                pp = Path(p).expanduser()
                if not pp.is_absolute():
                    pp = Path.cwd() / pp
                try:
                    width = int((qs.get("w") or ["320"])[0])
                except (TypeError, ValueError):
                    width = 320
                seek = None
                t_raw = (qs.get("t") or [""])[0].strip()
                if t_raw:
                    try:
                        seek = float(t_raw)
                    except ValueError:
                        seek = None
                try:
                    data, ctype = media_thumb(pp, width, self.app.data_dir / "thumbs", seek)
                except ValueError as exc:
                    return self._send_json({"error": str(exc)}, 404)
                except Exception as exc:  # noqa: BLE001
                    return self._send_json({"error": f"缩略图生成失败: {exc}"}, 500)
                return self._send_bytes(data, 200, ctype, cache="private, max-age=604800")
            if path == "/api/media/probe":
                p = (qs.get("path") or [""])[0].strip().strip('"')
                if not p:
                    return self._send_json({"error": "缺少 path 参数"}, 400)
                pp = Path(p).expanduser()
                if not pp.is_absolute():
                    pp = Path.cwd() / pp
                from ..media_resolve import describe_media
                try:
                    return self._send_json({"ok": True, "file": describe_media(pp)})
                except ValueError as exc:
                    return self._send_json({"error": str(exc)}, 400)
                except Exception as exc:  # noqa: BLE001
                    return self._send_json({"error": f"读取素材属性失败: {exc}"}, 400)
            if path == "/api/media/progress":
                from ..media_resolve import progress_snapshot
                return self._send_json(progress_snapshot())
            if path == "/api/jypack/inspect":
                p = (qs.get("path") or [""])[0].strip().strip('"')
                if not p:
                    return self._send_json({"error": "缺少 path 参数"}, 400)
                pp = Path(p).expanduser()
                if not pp.is_absolute():
                    pp = Path.cwd() / pp
                if not pp.exists():
                    return self._send_json({"error": f"文件/目录不存在: {pp}"}, 400)
                try:
                    detected = detect_format(pp)
                except Exception:
                    detected = None
                if detected == "dra":
                    from ..formats import resolve as resolve_mod
                    from ..formats.timelines import list_timelines
                    info = resolve_mod.dra_info(pp)
                    tls = list_timelines(pp, "dra")
                    return self._send_json({
                        "ok": True, "path": str(pp.resolve()), "kind": "dra",
                        "has_media": bool(info.get("has_media")),
                        "media_count": int(info.get("media_count") or 0),
                        "media_bytes": int(info.get("media_bytes") or 0),
                        "media_entries": (info.get("media_entries") or [])[:50],
                        "timelines": tls,
                        "timeline_count": len(tls),
                        "timeline": (tls[0] if tls else {}),
                    })
                from ..formats import jianying
                try:
                    info = jianying.inspect_jypack(pp)
                except ValueError as exc:
                    return self._send_json({"error": str(exc)}, 400)
                cont = info.get("container") or {}
                return self._send_json({
                    "ok": True, "path": str(pp.resolve()),
                    "kind": "draft_folder" if pp.is_dir() else ("jypack" if pp.suffix.lower() == ".jypack" else "zip"),
                    "has_media": bool(cont.get("has_media")),
                    "media_count": int(cont.get("media_count") or 0),
                    "media_entries": (cont.get("media_entries") or [])[:50],
                    "timelines": info.get("timelines") or [],
                    "timeline_count": int(info.get("timeline_count") or 0),
                    "timeline": info.get("timeline") or {},
                })
            return self._send_json({"error": "not found"}, 404)
        except ValueError as exc:
            return self._send_json({"error": str(exc)}, 400)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            return self._send_json({"error": f"服务器错误: {exc}"}, 500)

    def do_POST(self):
        try:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            if path == "/api/tasks":
                payload = self._read_json()
                spec = build_task_spec(payload)
                task = self.app.manager.submit(spec)
                return self._send_json({"task": task}, 201)
            if path.startswith("/api/tasks/"):
                parts = path.split("/")
                if len(parts) == 5 and parts[4] == "cancel":
                    task = self.app.manager.cancel(parts[3])
                    return self._send_json({"task": task})
                if len(parts) == 5 and parts[4] == "retry":
                    task = self.app.manager.retry(parts[3])
                    return self._send_json({"task": task}, 201)
            if path == "/api/tasks/clear":
                n = self.app.manager.clear_finished()
                return self._send_json({"ok": True, "removed": n})
            if path == "/api/service/restart":
                return self._handle_restart()
            if path == "/api/service/shutdown":
                return self._handle_shutdown()
            if path == "/api/reveal":
                payload = self._read_json()
                return self._send_json(self._reveal(payload.get("path", "")))
            if path == "/api/pick":
                payload = self._read_json()
                mode = str(payload.get("mode") or "file").strip().lower()
                if mode not in ("file", "dir"):
                    raise ValueError("mode 只能是 file 或 dir")
                res = pick_path(mode, payload.get("start") or "", payload.get("title") or "")
                return self._send_json(res)
            return self._send_json({"error": "not found"}, 404)
        except KeyError as exc:
            return self._send_json({"error": str(exc) or "任务不存在"}, 404)
        except ValueError as exc:
            return self._send_json({"error": str(exc)}, 400)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            return self._send_json({"error": f"服务器错误: {exc}"}, 500)

    def do_DELETE(self):
        try:
            path = unquote(urlparse(self.path).path)
            if path.startswith("/api/tasks/"):
                parts = path.split("/")
                if len(parts) == 4:
                    self.app.manager.remove(parts[3])
                    return self._send_json({"ok": True})
            return self._send_json({"error": "not found"}, 404)
        except KeyError as exc:
            return self._send_json({"error": str(exc) or "任务不存在"}, 404)
        except ValueError as exc:
            return self._send_json({"error": str(exc)}, 400)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            return self._send_json({"error": f"服务器错误: {exc}"}, 500)

    # ---- 静态文件 ----
    def _serve_static(self, rel: str):
        rel = rel.lstrip("/")
        target = (STATIC_DIR / rel).resolve()
        try:
            target.relative_to(STATIC_DIR.resolve())
        except ValueError:
            return self._send_json({"error": "forbidden"}, 403)
        if not target.is_file():
            return self._send_json({"error": "not found"}, 404)
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        return self._send_bytes(target.read_bytes(), 200, ctype)

    # ---- API 实现 ----
    def _preview(self, p: Path, xml_source: str = "auto", qs: dict | None = None) -> dict:
        qs = qs or {}
        try:
            idx = int((qs.get("timelineIndex") or ["0"])[0])
        except (TypeError, ValueError):
            idx = 0
        return preview_file(p, xml_source=xml_source, timeline_index=idx)

    def _health(self) -> dict:
        counts = self.app.manager.counts()
        return {
            "ok": True,
            "pid": os.getpid(),
            "host": self.app.host,
            "port": self.app.port,
            "started_at": self.app.started_at,
            "uptime_sec": round(time.time() - self.app.started_at, 2),
            "version": __version__,
            "cwd": str(self.app.cwd),
            "data_dir": str(self.app.data_dir),
            "task_counts": counts,
        }

    def _formats(self) -> dict:
        from ..formats import ALIASES

        items = []
        for name, h in HANDLERS.items():
            items.append({
                "name": name, "label": h.label, "extensions": list(h.extensions),
                "can_read": h.can_read, "can_write": h.can_write,
            })
        aliases = {k: v for k, v in ALIASES.items() if v and k != v}
        return {"formats": items, "aliases": aliases, "kinds": list(TASK_KINDS)}

    def _handle_restart(self):
        app = self.app
        with app.restart_lock:
            if app.restarting:
                return self._send_json({"ok": True, "message": "重启已在进行中"})
            app.restarting = True
        try:
            new_pid = app.spawn_successor()
        except Exception as exc:  # noqa: BLE001
            with app.restart_lock:
                app.restarting = False
            return self._send_json({"error": f"无法启动新服务进程: {exc}"}, 500)
        self._send_json({"ok": True, "message": "正在重启服务", "old_pid": os.getpid(), "new_pid": new_pid})
        app.schedule_stop(self.server, delay=0.4)

    def _handle_shutdown(self):
        app = self.app
        self._send_json({"ok": True, "message": "服务正在关闭"})
        app.schedule_stop(self.server, delay=0.3)

    def _reveal(self, path: str) -> dict:
        if not path:
            raise ValueError("缺少路径")
        p = Path(path)
        if not p.exists():
            p = p.parent
            if not p.exists():
                raise ValueError(f"路径不存在: {path}")
        try:
            if os.name == "nt":
                if p.is_file():
                    # explorer 不按标准 argv 规则解析：必须写成 /select,"带空格的路径"
                    subprocess.Popen(f'explorer /select,"{p}"')
                else:
                    os.startfile(str(p))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                # open 的参数不能带空串（会当成文件名报错）：文件用 -R 选中，目录直接打开
                args = ["open", "-R", str(p)] if p.is_file() else ["open", str(p)]
                subprocess.Popen(args)
            else:
                subprocess.Popen(["xdg-open", str(p if p.is_dir() else p.parent)])
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"无法打开位置: {exc}")
        return {"ok": True, "path": str(p)}


# ---------------------------------------------------------------------------
# 启动 / 停止 / 后台运行（供 scripts/start.bat / scripts/stop.bat 调用）
# ---------------------------------------------------------------------------

def resolve_data_dir(data_dir: str | None) -> Path:
    return (Path(data_dir).expanduser() if data_dir else Path.home() / ".timerliner_ui").resolve()


def _pid_file(data_path: Path) -> Path:
    return Path(data_path) / "ui.pid"


def _write_pid_file(data_path: Path, host: str, port: int, url: str):
    info = {"pid": os.getpid(), "host": host, "port": port, "url": url, "started_at": time.time()}
    f = _pid_file(data_path)
    tmp = f.with_suffix(".pid.tmp")
    tmp.write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, f)


def _read_pid_file(data_path: Path) -> dict | None:
    try:
        obj = json.loads(_pid_file(data_path).read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _remove_pid_file(data_path: Path):
    info = _read_pid_file(data_path)
    if info and info.get("pid") == os.getpid():
        try:
            _pid_file(data_path).unlink()
        except OSError:
            pass


def _pid_alive(pid: int) -> bool:
    if not pid:
        return False
    if os.name == "nt":
        try:
            import ctypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            SYNCHRONIZE = 0x00100000
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, int(pid))
            if not handle:
                return False
            try:
                # 已退出但句柄未释放时 WaitForSingleObject 立即返回 0
                return kernel32.WaitForSingleObject(handle, 0) != 0
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _base_url(host: str, port: int) -> str:
    url_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    return f"http://{url_host}:{int(port)}/"


def _http_json(method: str, url: str, payload=None, timeout: float = 3.0):
    import urllib.request

    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8") or "{}"
        return json.loads(body)


def _health_of(base: str, timeout: float = 2.0) -> dict | None:
    try:
        j = _http_json("GET", base.rstrip("/") + "/api/health", timeout=timeout)
        return j if isinstance(j, dict) and j.get("ok") else None
    except Exception:
        return None


def _spawn_detached(host: str, port: int, data_dir: Path, log_path: Path) -> subprocess.Popen:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    root = str(PROJECT_ROOT / "src")
    parts = [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]
    if root not in parts:
        env["PYTHONPATH"] = root + (os.pathsep + env.get("PYTHONPATH", "") if env.get("PYTHONPATH") else "")
    cmd = [sys.executable, "-m", "timerliner.web", "--host", host, "--port", str(port),
           "--data-dir", str(data_dir), "--no-browser"]
    kwargs: dict = dict(cwd=str(PROJECT_ROOT), env=env, stdin=subprocess.DEVNULL, close_fds=True)
    log = open(log_path, "ab")
    kwargs["stdout"] = log
    kwargs["stderr"] = subprocess.STDOUT
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    try:
        return subprocess.Popen(cmd, **kwargs)
    finally:
        log.close()  # 子进程已继承 fd，父进程不需要再占着


def cmd_status(host: str, port: int, data_dir: str | None) -> int:
    base = _base_url(host, port)
    health = _health_of(base)
    info = _read_pid_file(resolve_data_dir(data_dir))
    if health:
        print(f"运行中: {base}  PID {health.get('pid')}  端口 {health.get('port')}  "
              f"已运行 {round(float(health.get('uptime_sec', 0)))}s  版本 {health.get('version')}")
        return 0
    print(f"未运行（{base} 无响应）" + (f"；pid 文件: {info}" if info else ""))
    return 1


def cmd_detach(host: str, port: int, data_dir: str | None, open_browser: bool) -> int:
    data_path = resolve_data_dir(data_dir)
    base = _base_url(host, port)
    health = _health_of(base)
    if health:
        print(f"Timerliner UI 已在运行: {base}  PID {health.get('pid')}")
        if open_browser:
            try:
                webbrowser.open(base)
            except Exception:
                pass
        return 0

    data_path.mkdir(parents=True, exist_ok=True)
    log_path = data_path / "ui-server.log"
    proc = _spawn_detached(host, port, data_path, log_path)

    deadline = time.time() + 25.0
    started = None
    while time.time() < deadline:
        started = _health_of(base, timeout=1.5)
        if started and started.get("pid") == proc.pid:
            break
        if proc.poll() is not None:
            started = None
            break
        time.sleep(0.25)
    if not started:
        print(f"启动失败：{base} 无响应（日志: {log_path}）", file=sys.stderr)
        try:
            print(log_path.read_text(encoding="utf-8", errors="replace")[-800:], file=sys.stderr)
        except Exception:
            pass
        return 1
    print(f"Timerliner UI 已启动: {base}  PID {started.get('pid')}")
    print(f"  数据目录: {data_path}    日志: {log_path}")
    if os.name == "nt":
        print("  停止服务: 双击 scripts/stop.bat，或在页面右上角点「关闭服务」")
    elif sys.platform == "darwin":
        print("  停止服务: 双击 scripts/stop.command，或在页面右上角点「关闭服务」")
    else:
        print("  停止服务: python -m timerliner ui --stop，或在页面右上角点「关闭服务」")
    if open_browser:
        try:
            webbrowser.open(base)
        except Exception:
            pass
    return 0


def cmd_stop(host: str, port: int, data_dir: str | None) -> int:
    data_path = resolve_data_dir(data_dir)
    info = _read_pid_file(data_path) or {}
    base = info.get("url") or _base_url(host, port)
    health = _health_of(base)
    if not health:
        # pid 文件里的地址没响应时，再试一次默认地址
        alt = _base_url(host, port)
        if alt != base and _health_of(alt):
            base, health = alt, _health_of(alt)
    if not health:
        if info.get("pid") and _pid_alive(int(info["pid"])):
            pid = int(info["pid"])
            _kill_pid(pid)
            print(f"服务无响应，已按 pid 文件结束进程 {pid}")
        else:
            print("Timerliner UI 未在运行")
        try:
            _pid_file(data_path).unlink()
        except OSError:
            pass
        return 0

    pid = int(health.get("pid") or info.get("pid") or 0)
    try:
        _http_json("POST", base.rstrip("/") + "/api/service/shutdown", payload={}, timeout=4)
    except Exception:
        pass
    deadline = time.time() + 10.0
    while time.time() < deadline:
        if not _health_of(base, timeout=1.0) and not _pid_alive(pid):
            break
        time.sleep(0.25)
    if _health_of(base, timeout=1.0) or _pid_alive(pid):
        if pid:
            _kill_pid(pid)
            time.sleep(0.5)
        if _pid_alive(pid):
            print(f"停止失败：进程 {pid} 仍在运行", file=sys.stderr)
            return 1
    try:
        _pid_file(data_path).unlink()
    except OSError:
        pass
    print(f"Timerliner UI 已停止（PID {pid}，{base}）")
    return 0


def _kill_pid(pid: int):
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                           capture_output=True, text=True)
        else:
            import signal

            def _signal(sig):
                # 服务是 start_new_session 拉起的（自己就是进程组长）：连同子进程一起结束，
                # 对应 Windows 的 taskkill /T；不是组长就只结束自己
                try:
                    if os.getpgid(pid) == pid:
                        os.killpg(pid, sig)
                        return
                except OSError:
                    pass
                os.kill(pid, sig)

            _signal(signal.SIGTERM)
            time.sleep(0.4)
            if _pid_alive(pid):
                _signal(signal.SIGKILL)
    except Exception:
        pass


def run_server(host: str = "127.0.0.1", port: int = 8790, data_dir: str | None = None,
               open_browser: bool = False):
    data_path = resolve_data_dir(data_dir)
    data_path.mkdir(parents=True, exist_ok=True)
    manager = TaskManager(data_path)
    app = WebApp(host, port, data_path, manager)

    server = None
    deadline = time.time() + 15.0
    last_err: Exception | None = None
    warned = False
    while time.time() < deadline:
        try:
            server = HttpServer((host, port), app)
            break
        except OSError as exc:
            last_err = exc
            if not warned:
                print(f"端口 {port} 暂未释放，等待旧进程退出…")
                warned = True
            time.sleep(0.25)
    if server is None:
        raise RuntimeError(f"无法监听 {host}:{port}: {last_err}")

    app.port = server.server_address[1]
    url_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{url_host}:{app.port}/"
    _write_pid_file(data_path, host, app.port, url)
    print(f"Timerliner UI 已启动: {url}")
    print(f"  PID: {os.getpid()}   数据目录: {data_path}")
    print("  关闭服务: 页面右上角「关闭服务」或 Ctrl+C")
    if host not in ("127.0.0.1", "localhost", "::1"):
        print("  ! 当前监听非回环地址，页面无鉴权，请勿暴露到不可信网络")

    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        try:
            manager.stop()
        except Exception:
            pass
        try:
            server.server_close()
        except Exception:
            pass
        _remove_pid_file(data_path)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="timerliner.web", description="Timerliner Web 控制台")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--data-dir", default=None, help="任务持久化目录（默认 ~/.timerliner_ui）")
    ap.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    ap.add_argument("--detach", action="store_true", help="后台启动并等待就绪（已运行则不重复启动）")
    ap.add_argument("--stop", action="store_true", help="停止正在运行的 Timerliner UI 服务")
    ap.add_argument("--status", action="store_true", help="查看服务是否在运行")
    args = ap.parse_args(argv)
    try:
        if args.status:
            return cmd_status(args.host, args.port, args.data_dir)
        if args.stop:
            return cmd_stop(args.host, args.port, args.data_dir)
        if args.detach:
            return cmd_detach(args.host, args.port, args.data_dir, open_browser=not args.no_browser)
        return run_server(args.host, args.port, args.data_dir, open_browser=not args.no_browser)
    except KeyboardInterrupt:
        return 0
    except RuntimeError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
