#!/usr/bin/env python3
"""Timerliner 统一启动器：依赖检查 + 自动修复 + 启动程序（仅使用标准库）。

用法：
    python launcher.py                 # 检查依赖并后台启动 Web 控制台
    python launcher.py ui --stop       # 停止服务（仅检查依赖，不触发安装）
    python launcher.py ui --detach --port 8791
    python launcher.py --check         # 仅检查依赖并报告
    python launcher.py --fix           # 强制创建/修复项目 .venv 并安装依赖
    python launcher.py --no-fix ...    # 只检查、不自动安装
    python launcher.py --python /path/to/python3 ...   # 指定基础解释器
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from timerliner import bootstrap  # noqa: E402


def _parse(argv: list[str]) -> tuple[dict, list[str]]:
    opts = {"check": False, "fix": False, "no_fix": False, "python": None}
    forward: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--check":
            opts["check"] = True
        elif a == "--fix":
            opts["fix"] = True
        elif a == "--no-fix":
            opts["no_fix"] = True
        elif a == "--python" and i + 1 < len(argv):
            i += 1
            opts["python"] = argv[i]
        elif a in ("-h", "--help"):
            print(__doc__)
            raise SystemExit(0)
        else:
            forward.append(a)
        i += 1
    return opts, forward


def main(argv: list[str] | None = None) -> int:
    opts, forward = _parse(list(sys.argv[1:] if argv is None else argv))
    if opts["fix"]:
        py = bootstrap.ensure_venv(base_python=opts["python"], verbose=True)
        if py is None:
            return 1
        if opts["check"] or not forward:
            return 0
        return subprocess.call([str(py), "-m", "timerliner", *forward],
                               cwd=str(ROOT), env=bootstrap.child_env())

    if opts["check"]:
        # 检查启动器实际会使用的解释器（优先项目 .venv），而非当前终端解释器
        target = bootstrap.prepare_interpreter(base_python=opts["python"], auto_install=False, verbose=False)
        if target is None:
            bootstrap.check_current(verbose=True)
            return 1
        ok, detail = bootstrap.check_in_python(target)
        print(f"[Timerliner] 解释器：{target}")
        print(f"[Timerliner] 依赖检查{'通过' if ok else '未通过'}：{detail}")
        return 0 if ok else 1

    if not forward:
        forward = ["ui", "--detach"]
    # 查询/停止服务不需要安装重量级依赖；依赖缺失时给出清晰提示
    lightweight = len(forward) >= 2 and forward[0] == "ui" and forward[1] in ("--status", "--stop")
    auto_install = not opts["no_fix"] and not lightweight

    target = bootstrap.prepare_interpreter(
        base_python=opts["python"],
        auto_install=auto_install,
        force_venv=False,
        verbose=True,
    )
    if target is None:
        return 1
    return subprocess.call([str(target), "-m", "timerliner", *forward],
                           cwd=str(ROOT), env=bootstrap.child_env())


if __name__ == "__main__":
    raise SystemExit(main())
