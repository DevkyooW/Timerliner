#!/bin/bash
# Timerliner —— 查看服务是否在运行（macOS 双击可用；等价于 Windows 的 status.bat）
# 设置 TIMERLINER_NO_PAUSE=1 时结束前不再等待（便于自动化调用）
set -u
cd "$(dirname "$0")/.." || exit 1
export PYTHONUTF8=1

pause() {
  [ -n "${TIMERLINER_NO_PAUSE:-}" ] || read -r -p "按回车键关闭…" _ || true
}

PY="${TIMERLINER_PYTHON:-}"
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

"${PY}" launcher.py ui --status "$@"
rc=$?
[ -n "${TIMERLINER_NO_PAUSE:-}" ] || sleep 2
exit "${rc}"
