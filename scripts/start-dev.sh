#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_DIR="$ROOT_DIR/.autodemand"
LOG_DIR="$RUN_DIR/logs"
PID_FILE="$RUN_DIR/dev.pid"

need_command() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "缺少命令：$1，请先安装后再启动。"
    exit 1
  fi
}

is_running() {
  local pid="$1"
  [[ -n "$pid" ]] && kill -0 "$pid" >/dev/null 2>&1
}

port_in_use() {
  lsof -iTCP:"$1" -sTCP:LISTEN -n -P >/dev/null 2>&1
}

if [[ -f "$PID_FILE" ]]; then
  source "$PID_FILE"
  if is_running "${API_PID:-}" || is_running "${WEB_PID:-}"; then
    echo "AutoDemand 开发服务已在运行。请先执行 pnpm stop:dev。"
    exit 1
  fi
  rm -f "$PID_FILE"
fi

need_command pnpm
need_command uv
need_command lsof

if port_in_use 8000; then
  echo "端口 8000 已被占用，请停止占用进程后再执行 pnpm start:dev。"
  exit 1
fi

if port_in_use 5173; then
  echo "端口 5173 已被占用，请停止占用进程后再执行 pnpm start:dev。"
  exit 1
fi

mkdir -p "$LOG_DIR"
cd "$ROOT_DIR"

echo "同步前后端依赖..."
pnpm install
uv sync --project apps/api --dev

echo "执行数据库迁移..."
uv run --project apps/api alembic -c apps/api/alembic.ini upgrade head

echo "启动 API 服务：http://127.0.0.1:8000"
uv run --project apps/api uvicorn app.main:app --reload --host 127.0.0.1 --port 8000 \
  >"$LOG_DIR/api.log" 2>&1 &
API_PID=$!

echo "启动 Web 服务：http://127.0.0.1:5173"
pnpm --dir apps/web dev >"$LOG_DIR/web.log" 2>&1 &
WEB_PID=$!

cat >"$PID_FILE" <<EOF
API_PID=$API_PID
WEB_PID=$WEB_PID
EOF

echo "AutoDemand 开发服务已启动。"
echo "前端地址：http://127.0.0.1:5173"
echo "API 地址：http://127.0.0.1:8000"
echo "日志目录：$LOG_DIR"
echo "停止服务：pnpm stop:dev"
