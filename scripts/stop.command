#!/bin/bash
# Timerliner —— 停止整个服务（macOS 双击可用；等价于 Windows 的 stop.bat）
# 先调 /api/service/shutdown 优雅关闭，超时按 ui.pid 结束进程组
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

"${PY}" launcher.py ui --stop "$@"
rc=$?
if [ "${rc}" -ne 0 ]; then
  echo "停止失败（退出码 ${rc}）"
  pause
  exit 1
fi

[ -n "${TIMERLINER_NO_PAUSE:-}" ] || sleep 2
exit 0
