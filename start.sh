#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIST="$ROOT_DIR/frontend/dist/index.html"
VENV_DIR="$ROOT_DIR/.venv"
HOST="${LCM_HOST:-127.0.0.1}"
PORT="${LCM_PORT:-8000}"

echo "=================================================="
echo "  契盾 · 本地智能合同管理系统 (macOS / Linux 启动)"
echo "=================================================="

# 首次运行或缺少前端构建产物时，自动调用跨平台 bootstrap 初始化
if [ ! -x "$VENV_DIR/bin/uvicorn" ] || [ ! -f "$FRONTEND_DIST" ]; then
  echo "[1/3] 首次运行：正在初始化虚拟环境并构建前端..."
  PYTHON_BIN="$(command -v python3 || command -v python || true)"
  if [ -z "$PYTHON_BIN" ]; then
    echo "错误：未找到 python3，请先安装 Python 3.11+ 后重试。"
    exit 1
  fi
  "$PYTHON_BIN" "$ROOT_DIR/scripts/bootstrap.py"
fi

open_browser() {
  local url="$1"
  if command -v open >/dev/null 2>&1; then
    open "$url" >/dev/null 2>&1 || true
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$url" >/dev/null 2>&1 || true
  fi
}

# 若服务已在运行则直接打开浏览器，避免端口冲突报错
if curl -sf "http://$HOST:$PORT/api/v1/health" >/dev/null 2>&1; then
  echo "服务已在 http://$HOST:$PORT 运行，正在打开浏览器..."
  open_browser "http://$HOST:$PORT"
  exit 0
fi

echo "[2/3] 正在启动本地服务 http://$HOST:$PORT ..."
(
  for _ in $(seq 1 40); do
    if curl -sf "http://$HOST:$PORT/api/v1/health" >/dev/null 2>&1; then
      open_browser "http://$HOST:$PORT"
      exit 0
    fi
    sleep 0.5
  done
) &

echo "[3/3] 服务启动中（按 Ctrl+C 停止服务）"
cd "$BACKEND_DIR"
exec "$VENV_DIR/bin/uvicorn" app.main:app --host "$HOST" --port "$PORT"
