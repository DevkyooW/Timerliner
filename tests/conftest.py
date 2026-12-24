"""测试环境：确保 src/timerliner 可被当前进程及子进程导入。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
SRC_STR = str(SRC)

if SRC_STR not in sys.path:
    sys.path.insert(0, SRC_STR)

existing = os.environ.get("PYTHONPATH", "")
parts = [p for p in existing.split(os.pathsep) if p]
if SRC_STR not in parts:
    os.environ["PYTHONPATH"] = SRC_STR + (os.pathsep + existing if existing else "")
