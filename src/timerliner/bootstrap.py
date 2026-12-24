"""Timerliner 启动引导：依赖检查与自动修复（仅使用 Python 标准库）。

设计要点：
- 本模块不得导入任何第三方库，保证在“依赖尚未安装”时也能运行。
- 依赖清单以 config/requirements.txt 为唯一来源。
- 自动修复策略：在项目内创建/修复 .venv 并安装缺失依赖，不污染系统 Python。
"""
from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

APP_NAME = "Timerliner"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = PROJECT_ROOT / "src"
VENV_DIR = PROJECT_ROOT / ".venv"
REQUIREMENTS_FILE = PROJECT_ROOT / "config" / "requirements.txt"
BOOTSTRAP_ENV = "TIMERLINER_BOOTSTRAPPED"
PYTHON_ENV = "TIMERLINER_PYTHON"

# 发行包名 -> Python 导入名（多数一致，这里显式列出便于日后扩展）
IMPORT_NAMES = {
    "opentimelineio": "opentimelineio",
    "lxml": "lxml",
    "pyaaf2": "aaf2",
    "cryptography": "cryptography",
}

_REQ_RE = re.compile(r"^\s*([A-Za-z0-9_.\-]+)\s*(>=|==|~=|>)?\s*([0-9][0-9A-Za-z._-]*)?")
_VER_RE = re.compile(r"(\d+)")


def _log(msg: str) -> None:
    print(f"[{APP_NAME}] {msg}", flush=True)


def parse_requirements(path: Path = REQUIREMENTS_FILE) -> list[tuple[str, str, str]]:
    """返回 [(dist_name, operator, min_version), ...]。"""
    out: list[tuple[str, str, str]] = []
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        m = _REQ_RE.match(line)
        if not m:
            continue
        name, op, ver = m.group(1), m.group(2) or "", m.group(3) or ""
        out.append((name, op, ver))
    return out


def _version_tuple(s: str) -> tuple[int, ...]:
    return tuple(int(x) for x in _VER_RE.findall(s or ""))


def _dist_version(dist_name: str) -> str | None:
    try:
        from importlib.metadata import version

        return version(dist_name)
    except Exception:  # noqa: BLE001
        return None


def check_current(verbose: bool = False) -> tuple[bool, list[str]]:
    """检查当前解释器的依赖是否齐全，返回 (是否齐全, 问题描述列表)。"""
    problems: list[str] = []
    ok_names: list[str] = []
    for dist, op, min_ver in parse_requirements():
        imp = IMPORT_NAMES.get(dist.lower(), dist.replace("-", "_"))
        if importlib.util.find_spec(imp) is None:
            problems.append(f"{dist}（未安装）")
            continue
        installed = _dist_version(dist)
        if op in (">=", ">", "==") and min_ver and installed:
            got, want = _version_tuple(installed), _version_tuple(min_ver)
            n = max(len(got), len(want))
            got += (0,) * (n - len(got))
            want += (0,) * (n - len(want))
            bad = got > want if op == ">" else got < want
            if bad:
                problems.append(f"{dist}（当前 {installed}，需要 {op}{min_ver}）")
                continue
        ok_names.append(dist)
    if verbose:
        if problems:
            _log("依赖检查未通过：" + "、".join(problems))
        else:
            _log("依赖检查通过：" + "、".join(ok_names))
    return (not problems), problems


def check_in_python(python: Path | str) -> tuple[bool, str]:
    """在指定解释器中执行依赖自检，返回 (是否齐全, 输出)。"""
    try:
        proc = subprocess.run(
            [str(python), str(Path(__file__).resolve()), "--check-deps"],
            capture_output=True, text=True, timeout=30, check=False,
        )
        return proc.returncode == 0, (proc.stdout + proc.stderr).strip()
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def venv_python(venv_dir: Path = VENV_DIR) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def is_project_venv() -> bool:
    try:
        return Path(sys.prefix).resolve() == VENV_DIR.resolve()
    except OSError:
        return False


def child_env() -> dict:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    parts = [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]
    src = str(SRC_DIR)
    if src not in parts:
        env["PYTHONPATH"] = src + (os.pathsep + env.get("PYTHONPATH", "") if env.get("PYTHONPATH") else "")
    return env


def _run(cmd: list[str], env: dict | None = None) -> bool:
    try:
        proc = subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=env or child_env(), check=False)
        return proc.returncode == 0
    except OSError as exc:
        _log(f"执行失败：{' '.join(cmd)} -> {exc}")
        return False


def ensure_venv(base_python: Path | str | None = None, verbose: bool = True) -> Path | None:
    """创建/修复项目 .venv 并安装 config/requirements.txt，成功返回 venv 解释器路径。"""
    base = str(base_python or sys.executable)
    py = venv_python()
    if not py.is_file():
        if verbose:
            _log(f"正在创建项目虚拟环境 {VENV_DIR.name} …（基础解释器：{base}）")
        if not _run([base, "-m", "venv", str(VENV_DIR)]):
            return None
    if not py.is_file():
        _log(f"虚拟环境解释器不存在：{py}")
        return None

    if verbose:
        _log("正在检查/安装 pip …")
    if not _run_quiet([str(py), "-m", "pip", "--version"]):
        if not _run([str(py), "-m", "ensurepip", "--upgrade"]):
            _log("pip 初始化失败，请手动执行：" + f'"{py}" -m ensurepip --upgrade')
            return None

    if not REQUIREMENTS_FILE.is_file():
        _log(f"缺少依赖清单：{REQUIREMENTS_FILE}")
        return None
    if verbose:
        _log(f"正在安装依赖：{REQUIREMENTS_FILE.relative_to(PROJECT_ROOT)}")
    ok, out = _run_pip_install(str(py))
    if not ok:
        _log(f"依赖安装失败：\n{out[-1200:]}")
        _log(f"可手动执行：\"{py}\" -m pip install -r \"{REQUIREMENTS_FILE}\"")
        return None
    good, detail = check_in_python(py)
    if not good:
        _log(f"安装后仍有依赖缺失：{detail}")
        return None

    # src layout：把项目本身以可编辑方式装进 .venv，确保终端直接运行
    # `python -m timerliner` / `timerliner` 也能找到包（不强制要求成功）
    if verbose:
        _log("正在安装 Timerliner 包（可编辑模式）…")
    ok_pkg, out_pkg = _run_pip_install(str(py), editable=True)
    if not ok_pkg:
        _log(f"提示：可编辑安装未完成（启动器仍可通过 PYTHONPATH 运行）：\n{out_pkg[-600:]}")

    if verbose:
        _log(f"依赖就绪，使用解释器：{py}")
    return py


def _run_quiet(cmd: list[str]) -> bool:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=30)
        return proc.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def _run_pip_install(py: str, editable: bool = False) -> tuple[bool, str]:
    cmd = ([py, "-m", "pip", "install", "--disable-pip-version-check", "-e", "."]
           if editable else
           [py, "-m", "pip", "install", "--disable-pip-version-check", "-r", str(REQUIREMENTS_FILE)])
    try:
        proc = subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=child_env(),
                              capture_output=True, text=True, check=False, timeout=900)
        out = proc.stdout + proc.stderr
        return proc.returncode == 0, out
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def prepare_interpreter(
    base_python: str | None = None,
    auto_install: bool = True,
    force_venv: bool = False,
    verbose: bool = True,
) -> Path | None:
    """挑选可用的解释器；必要时创建/修复 .venv。"""
    base = base_python or os.environ.get(PYTHON_ENV) or sys.executable
    py = venv_python()

    # 已存在且依赖齐全的项目 .venv 优先使用（除非明确指定外部解释器）
    if py.is_file() and not base_python and not os.environ.get(PYTHON_ENV):
        good, _ = check_in_python(py)
        if good:
            return py

    ok, problems = check_current(verbose=False)
    if ok and not force_venv:
        return Path(sys.executable)

    if not auto_install:
        if verbose:
            _log("依赖检查未通过：" + "、".join(problems))
            _log(f"请运行安装命令：\"{base}\" -m pip install -r \"{REQUIREMENTS_FILE}\"")
            _log("或直接运行启动器（会自动创建项目 .venv 并装好依赖）")
        return None

    if verbose:
        if ok and force_venv:
            _log("正在准备项目虚拟环境 .venv …")
        else:
            _log("检测到缺失依赖：" + "、".join(problems))
            _log("将自动创建/修复项目内 .venv 并安装依赖，不改动系统 Python …")
    return ensure_venv(base_python=base, verbose=verbose)


def ensure_in_process(auto_install: bool = True) -> bool:
    """供 `python -m timerliner ...` 调用：检查依赖，必要时自动修复并切换到 .venv 重启。"""
    env = child_env()
    env[BOOTSTRAP_ENV] = "1"
    ok, problems = check_current(verbose=False)
    if ok:
        return True

    if not auto_install or os.environ.get(BOOTSTRAP_ENV) == "1":
        _log("依赖检查未通过：" + "、".join(problems))
        _log(f"请运行：\"{sys.executable}\" -m pip install -r \"{REQUIREMENTS_FILE}\"")
        _log("或双击 scripts/start.command（Windows 为 scripts/start.bat）自动修复依赖")
        return False

    _log("检测到缺失依赖：" + "、".join(problems))
    _log("正在自动创建/修复项目内 .venv 并安装依赖…")
    py = ensure_venv(base_python=sys.executable, verbose=True)
    if py is None:
        return False
    _log("依赖已就绪，正在用项目虚拟环境重新启动…")
    cmd = [str(py), "-m", "timerliner", *sys.argv[1:]]
    try:
        rc = subprocess.call(cmd, cwd=str(PROJECT_ROOT), env=env)
    except OSError as exc:
        _log(f"重启失败：{exc}")
        return False
    raise SystemExit(rc)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--check-deps"]:
        ok, problems = check_current(verbose=False)
        if ok:
            print("OK")
            return 0
        print("MISSING: " + "、".join(problems))
        return 1
    ok, problems = check_current(verbose=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
