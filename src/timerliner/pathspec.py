"""平台无关的路径 / URL 规范化（Windows + macOS 双端兼容层）。

各格式读写端拿到的媒体引用（OTIO ``target_url``、xmeml ``pathurl``、FCPXML ``src``、
PRPROJ ``FilePath``、Resolve ``MediaFilePath``、剪映草稿 ``path``）可能是：

- POSIX 绝对路径：``/Users/me/a.mp4``
- Windows 盘符路径：``C:\\dir\\a.mp4`` 或 ``C:/dir/a.mp4``
- UNC 路径：``\\\\server\\share\\a.mp4``
- file URL：``file:///Users/me/a.mp4``、``file://localhost/D:/dir/a.mp4``、``file://server/share/x.mp4``
- 包内 / 工程内相对路径：``media/a.mp4``、``media\\a.mp4``
- 其它 URL：``https://...``

不能直接用本机 ``pathlib`` 解释这些字符串：macOS 上反斜杠只是普通字符、盘符不是绝对路径
（``Path("D:\\dir\\a.mp4").name`` 会返回整串）；Windows 上 POSIX 绝对路径会被当成「当前盘根」。
本模块按「原产平台」判断形态，给出双端一致的：

- :func:`basename` —— 同时把 ``/`` 与 ``\\`` 当分隔符（并解 ``file://`` 与 ``%XX``）
- :func:`local_path` —— 尽量换算成本机 ``Path``（file URL / 盘符 / UNC / 反斜杠归一）
- :func:`to_file_url` —— 写端生成 file URI（Windows 形态按 Windows 规则，POSIX 按 POSIX 规则）
- :func:`sanitize_filename` / :func:`safe_rel_parts` / :func:`safe_join` —— 落盘文件名与
  包内路径安全（两端合法、且不跳出输出目录）

设计原则：**只修跨端会坏的行为，不改本机已正确的行为**——本机存在的路径仍走原来的
``Path.resolve().as_uri()``，相对路径仍原样保留。
"""
from __future__ import annotations

import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import unquote, urlsplit

__all__ = [
    "has_drive",
    "is_unc",
    "is_windows_path",
    "is_posix_abs",
    "is_absolute_any",
    "basename",
    "local_path",
    "to_file_url",
    "sanitize_filename",
    "safe_rel_parts",
    "safe_join",
]

# 盘符：C:\x、C:/x、C:（不带斜杠的盘符相对路径也算 Windows 形态）
_DRIVE_RE = re.compile(r"^[A-Za-z]:(?=[\\/]|$)")
# UNC：\\server\share（只认反斜杠形态；//host/share 在 POSIX 上是合法绝对路径，不判为 UNC）
_UNC_RE = re.compile(r"^\\\\[^\\/]+")
# Windows 文件名非法字符 + 控制字符
_ILLEGAL_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)
_MAX_NAME_BYTES = 200


def _s(value) -> str:
    return str(value or "").strip()


def has_drive(value) -> bool:
    """是否带 Windows 盘符（``C:\\x`` / ``C:/x`` / ``C:``）。"""
    return bool(_DRIVE_RE.match(_s(value)))


def is_unc(value) -> bool:
    """是否是反斜杠形态的 UNC 路径（``\\\\server\\share\\x``）。"""
    return bool(_UNC_RE.match(_s(value)))


def is_windows_path(value) -> bool:
    return has_drive(value) or is_unc(value)


def is_posix_abs(value) -> bool:
    s = _s(value)
    return s.startswith("/") and not is_unc(s)


def is_absolute_any(value) -> bool:
    """在「原产平台」意义上是否绝对路径（Windows 盘符 / UNC / POSIX 绝对）。"""
    return is_windows_path(value) or is_posix_abs(value)


def basename(value) -> str:
    """取文件名（``/`` 与 ``\\`` 都当分隔符；file:// 等 URL 先取 path 并解 %XX）。"""
    s = _s(value)
    if not s:
        return ""
    if "://" in s:
        try:
            s = unquote(urlsplit(s).path or "")
        except Exception:  # noqa: BLE001
            pass
    s = s.replace("\\", "/").rstrip("/")
    if not s:
        return ""
    return s.rsplit("/", 1)[-1]


def local_path(value, base_dir=None, *, unquote_plain: bool = False) -> Path | None:
    """把媒体引用换算成本机 ``Path``；不是本地路径（http(s) 等）返回 ``None``。

    - ``file://`` → 解 URL；``file://server/share/x`` 还原成 UNC；``file://localhost/D:/x``
      的前导斜杠在**两端都**去掉（否则 macOS 上会变成根目录下的 ``/D:``）。
    - 其它 ``scheme://`` → ``None``。
    - 普通路径：POSIX 上把 ``\\`` 归一成 ``/``（Windows 产出的 ``media\\a.mp4`` 才能解析）。
    - ``base_dir`` 给定时，相对路径（按原产平台判断）拼到 base_dir 下。

    ``unquote_plain=True`` 时对非 URL 字符串也做 ``%XX`` 解码（保持 otio_json 旧行为）。
    """
    s = _s(value)
    if not s:
        return None
    if s.lower().startswith("file://"):
        try:
            parts = urlsplit(s)
        except Exception:  # noqa: BLE001
            return None
        raw = unquote(parts.path or "")
        netloc = (parts.netloc or "").strip()
        if netloc and netloc.lower() != "localhost":
            raw = "//" + netloc + raw
        if len(raw) > 2 and raw[0] == "/" and raw[1].isalpha() and raw[2] == ":":
            raw = raw[1:]
        p = Path(raw)
    elif "://" in s:
        return None
    else:
        raw = unquote(s) if unquote_plain else s
        if os.name != "nt":
            raw = raw.replace("\\", "/")
        p = Path(raw)
    if base_dir is not None and not is_absolute_any(str(p)):
        p = Path(base_dir) / p
    return p


def to_file_url(value) -> str:
    """把媒体引用写成 file URI（写端用）。

    - 已是 URL（含 ``://``）→ 原样返回。
    - 本机存在的路径 → 保持旧行为：``Path.resolve().as_uri()``。
    - 否则按**原产平台**转换：Windows 形态用 ``PureWindowsPath``（与 Windows 上产出的字节一致，
      如 ``file:///D:/dir/a.mp4`` / ``file://server/share/x.mp4``），POSIX 绝对路径用
      ``PurePosixPath``（``file:///Users/me/a.mp4``）。
    - 相对路径 → 原样返回（不猜 base，保持向后兼容）。
    """
    s = str(value or "")
    if not s or "://" in s:
        return s
    try:
        p = Path(s)
        if p.exists():
            return p.resolve().as_uri()
    except Exception:  # noqa: BLE001
        pass
    if is_windows_path(s):
        try:
            return PureWindowsPath(s).as_uri()
        except Exception:  # noqa: BLE001
            return s
    if s.startswith("/"):
        try:
            return PurePosixPath(s).as_uri()
        except Exception:  # noqa: BLE001
            return s
    return s


def _trim_bytes(name: str, limit: int = _MAX_NAME_BYTES) -> str:
    if len(name.encode("utf-8", "ignore")) <= limit:
        return name
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    else:
        ext = "." + ext
    while stem and len((stem + ext).encode("utf-8", "ignore")) > limit:
        stem = stem[:-1]
    return (stem or "clip") + ext


def sanitize_filename(name, fallback: str = "clip") -> str:
    """把任意来源的文件名清洗成**双端都合法**的文件名。

    只替换 Windows 非法字符（``<>:"/\\|?*`` 与控制字符）、去掉结尾的点和空格、避开保留设备名、
    限制字节长度；本来就合法的名字原样返回（不改变既有行为）。
    """
    s = str(name or "")
    s = _ILLEGAL_CHARS.sub("_", s)
    s = s.strip().rstrip(". ")
    if not s or s in (".", ".."):
        return fallback
    stem, dot, _ext = s.rpartition(".")
    base = stem if dot else s
    if base.upper() in _RESERVED_NAMES:
        s = "_" + s
    return _trim_bytes(s)


def safe_rel_parts(rel) -> list[str]:
    """把包内 / 工程内相对路径拆成**安全的**目录段（不越界、双端合法）。

    - ``\\`` 归一为 ``/``；丢弃空段、``.`、`..`；
    - 盘符段（``C:``）与非法字符被清洗（``C:/x`` → ``C_/x``），因此不会变成绝对路径。
    """
    s = str(rel or "").replace("\\", "/")
    parts: list[str] = []
    for seg in s.split("/"):
        if not seg or seg in (".", ".."):
            continue
        clean = sanitize_filename(seg, fallback="_")
        if clean in (".", ".."):
            continue
        parts.append(clean)
    return parts


def safe_join(root, rel) -> Path:
    """在 ``root`` 下安全地拼出 ``rel``（清洗 + 越界兜底），返回目标 ``Path``。"""
    base = Path(root)
    parts = safe_rel_parts(rel)
    if not parts:
        return base
    target = base.joinpath(*parts)
    try:
        rb = base.resolve()
        rt = target.resolve()
        if rt != rb and rb not in rt.parents:
            return base / sanitize_filename(basename(rel), fallback="clip")
    except OSError:
        pass
    return target
