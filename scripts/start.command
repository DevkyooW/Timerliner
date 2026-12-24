#!/bin/bash
# Timerliner —— 后台启动 Web 控制台（macOS 双击可用；等价于 Windows 的 start.bat）
# 启动器会自动检查依赖，缺失时自动创建/修复项目内 .venv 并安装
# 额外参数原样透传，例如：./scripts/start.command --port 8791 --no-browser
# 设置 TIMERLINER_NO_PAUSE=1 时结束前不再等待（便于自动化调用）
set -u
cd "$(dirname "$0")/.." || exit 1
export PYTHONUTF8=1

# 注意：中文 locale 下 bash 会把紧跟变量名的全角字符（如「）」）当成变量名的一部分，
# 所以下面所有变量引用一律写成 ${var} 形式，不要写成 $var。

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

"${PY}" launcher.py ui --detach "$@"
rc=$?
if [ "${rc}" -ne 0 ]; then
  echo "启动失败（退出码 ${rc}）"
  pause
  exit 1
fi

[ -n "${TIMERLINER_NO_PAUSE:-}" ] || sleep 2
exit 0
