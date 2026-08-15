#!/usr/bin/env bash
# 一键启动 x-quant 前后端（Ctrl+C 同时停止）
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$ROOT/backend"
FRONTEND_DIR="$ROOT/frontend"
HOST="${XQUANT_HOST:-127.0.0.1}"
PORT="${XQUANT_PORT:-8001}"
FRONTEND_PORT="${XQUANT_FRONTEND_PORT:-5173}"
LOG_DIR="${XQUANT_LOG_DIR:-$ROOT/data/logs}"
mkdir -p "$LOG_DIR"

BACKEND_PID=""
FRONTEND_PID=""

cleanup() {
  trap - EXIT INT TERM
  echo
  echo "→ 正在停止服务…"
  if [[ -n "${FRONTEND_PID}" ]] && kill -0 "$FRONTEND_PID" 2>/dev/null; then
    kill "$FRONTEND_PID" 2>/dev/null || true
    wait "$FRONTEND_PID" 2>/dev/null || true
  fi
  if [[ -n "${BACKEND_PID}" ]] && kill -0 "$BACKEND_PID" 2>/dev/null; then
    kill "$BACKEND_PID" 2>/dev/null || true
    wait "$BACKEND_PID" 2>/dev/null || true
  fi
  # 兜底：按端口清理本项目残留进程
  if command -v lsof >/dev/null 2>&1; then
    lsof -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | xargs kill 2>/dev/null || true
    lsof -tiTCP:"$FRONTEND_PORT" -sTCP:LISTEN 2>/dev/null | xargs kill 2>/dev/null || true
  fi
  echo "✓ 已停止"
}
trap cleanup EXIT INT TERM

need_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "缺少命令：$1" >&2
    exit 1
  fi
}

port_in_use() {
  local p="$1"
  if command -v lsof >/dev/null 2>&1; then
    lsof -tiTCP:"$p" -sTCP:LISTEN >/dev/null 2>&1
  else
    return 1
  fi
}

wait_http() {
  local url="$1"
  local name="$2"
  local tries="${3:-60}"
  local i
  for ((i = 1; i <= tries; i++)); do
    if curl -sf "$url" >/dev/null 2>&1; then
      echo "✓ $name 就绪：$url"
      return 0
    fi
    sleep 0.5
  done
  echo "✗ $name 启动超时：$url" >&2
  return 1
}

echo "═══ x-quant 一键启动 ═══"
need_cmd python3
need_cmd npm
need_cmd curl

# —— 后端依赖 ——
if [[ ! -d "$BACKEND_DIR/.venv" ]]; then
  echo "→ 创建后端虚拟环境…"
  python3 -m venv "$BACKEND_DIR/.venv"
fi
# shellcheck disable=SC1091
source "$BACKEND_DIR/.venv/bin/activate"
if [[ ! -f "$BACKEND_DIR/.venv/.deps_ok" ]] || [[ "$BACKEND_DIR/requirements.txt" -nt "$BACKEND_DIR/.venv/.deps_ok" ]]; then
  echo "→ 安装后端依赖…"
  pip install -q -r "$BACKEND_DIR/requirements.txt"
  touch "$BACKEND_DIR/.venv/.deps_ok"
fi

# —— 前端依赖 ——
if [[ ! -d "$FRONTEND_DIR/node_modules" ]]; then
  echo "→ 安装前端依赖…"
  (cd "$FRONTEND_DIR" && npm install)
fi

if port_in_use "$PORT"; then
  echo "⚠ 端口 $PORT 已被占用，尝试结束旧进程…"
  lsof -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | xargs kill 2>/dev/null || true
  sleep 1
fi
if port_in_use "$FRONTEND_PORT"; then
  echo "⚠ 端口 $FRONTEND_PORT 已被占用，尝试结束旧进程…"
  lsof -tiTCP:"$FRONTEND_PORT" -sTCP:LISTEN 2>/dev/null | xargs kill 2>/dev/null || true
  sleep 1
fi

echo "→ 启动后端 http://${HOST}:${PORT}"
(
  cd "$BACKEND_DIR"
  export XQUANT_HOST="$HOST"
  export XQUANT_PORT="$PORT"
  exec python run.py
) >"$LOG_DIR/backend.log" 2>&1 &
BACKEND_PID=$!

echo "→ 启动前端 http://127.0.0.1:${FRONTEND_PORT}"
(
  cd "$FRONTEND_DIR"
  exec npm run dev -- --host 127.0.0.1 --port "$FRONTEND_PORT"
) >"$LOG_DIR/frontend.log" 2>&1 &
FRONTEND_PID=$!

wait_http "http://${HOST}:${PORT}/api/health" "后端"
wait_http "http://127.0.0.1:${FRONTEND_PORT}" "前端"

echo
echo "前端：http://127.0.0.1:${FRONTEND_PORT}"
echo "后端：http://${HOST}:${PORT}"
echo "日志：$LOG_DIR/backend.log · $LOG_DIR/frontend.log"
echo "按 Ctrl+C 停止前后端"
echo

# 阻塞等待任一子进程退出
while kill -0 "$BACKEND_PID" 2>/dev/null && kill -0 "$FRONTEND_PID" 2>/dev/null; do
  sleep 1
done

if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
  echo "后端已退出，详见 $LOG_DIR/backend.log" >&2
  exit 1
fi
if ! kill -0 "$FRONTEND_PID" 2>/dev/null; then
  echo "前端已退出，详见 $LOG_DIR/frontend.log" >&2
  exit 1
fi
