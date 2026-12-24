#!/bin/bash
# otio-bridge Web 控制台 —— 后台启动（macOS 双击可用；等价于 Windows 的 start_ui.bat）
# 额外参数原样透传，例如：./start_ui.command --port 8791 --no-browser
# 设置 OTIO_BRIDGE_NO_PAUSE=1 时结束前不再等待（便于自动化调用）
# 解释器优先级：OTIO_BRIDGE_PYTHON > 项目内 .venv/bin/python > python3 > python
set -u
cd "$(dirname "$0")" || exit 1
export PYTHONUTF8=1

# 注意：中文 locale 下 bash 会把紧跟变量名的全角字符（如「）」）当成变量名的一部分，
# 所以下面所有变量引用一律写成 ${var} 形式，不要写成 $var。

pause() {
  [ -n "${OTIO_BRIDGE_NO_PAUSE:-}" ] || read -r -p "按回车键关闭…" _ || true
}

PY="${OTIO_BRIDGE_PYTHON:-}"
if [ -z "${PY}" ] && [ -x ".venv/bin/python" ]; then
  PY=".venv/bin/python"
fi
if [ -z "${PY}" ]; then
  for c in python3 python; do
    if command -v "${c}" >/dev/null 2>&1; then
      PY="${c}"
      break
    fi
  done
fi
if [ -z "${PY}" ]; then
  echo "未找到 python3（需要 Python 3.9+）"
  pause
  exit 1
fi

# 依赖预检：缺必需模块就直接给安装提示，不甩 traceback
MISSING="$("${PY}" -c 'import importlib.util as u; print(" ".join(m for m in ("opentimelineio", "lxml") if u.find_spec(m) is None))' 2>/dev/null || echo "opentimelineio lxml")"
if [ -n "${MISSING}" ]; then
  echo "当前 Python 缺少依赖：${MISSING}"
  echo "  解释器：$("${PY}" -V 2>&1)（$(command -v "${PY}" || echo "${PY}")）"
  echo "安装依赖（二选一）："
  echo "  1) 装到当前解释器：  \"${PY}\" -m pip install -r requirements.txt"
  echo "  2) 在项目目录建虚拟环境（推荐）："
  echo "       python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt"
  echo "     建好后本脚本会自动改用 .venv，无需再设置环境变量。"
  pause
  exit 1
fi

"${PY}" -m otio_bridge ui --detach "$@"
rc=$?
if [ "${rc}" -ne 0 ]; then
  echo "启动失败（退出码 ${rc}）"
  pause
  exit 1
fi

[ -n "${OTIO_BRIDGE_NO_PAUSE:-}" ] || sleep 2
exit 0
