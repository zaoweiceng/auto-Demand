#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STATE_DIR="$ROOT_DIR/.autodemand"
LOG_DIR="$STATE_DIR/logs"
API_PID_FILE="$STATE_DIR/api.pid"
WEB_PID_FILE="$STATE_DIR/web.pid"

need_command() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "缺少命令：$1，请先安装后再启动。"
    exit 1
  fi
}

is_running() {
  local pid_file="$1"
  if [[ -f "$pid_file" ]]; then
    local pid
    pid="$(cat "$pid_file")"
    [[ -n "$pid" ]] && kill -0 "$pid" >/dev/null 2>&1
  else
    return 1
  fi
}

port_in_use() {
  local port="$1"
  lsof -iTCP:"$port" -sTCP:LISTEN -n -P >/dev/null 2>&1
}

start_service() {
  local name="$1"
  local pid_file="$2"
  local log_file="$3"
  shift 3

  if is_running "$pid_file"; then
    echo "$name 已在运行，PID $(cat "$pid_file")。"
    return
  fi

  echo "启动 $name，日志：$log_file"
  (
    cd "$ROOT_DIR"
    exec "$@"
  ) >"$log_file" 2>&1 &
  echo "$!" >"$pid_file"
}

need_command lsof
need_command pnpm
need_command uv

mkdir -p "$LOG_DIR"

if port_in_use 8000 && ! is_running "$API_PID_FILE"; then
  echo "端口 8000 已被其他进程占用，请先释放后再启动 API。"
  exit 1
fi

if port_in_use 5173 && ! is_running "$WEB_PID_FILE"; then
  echo "端口 5173 已被其他进程占用，请先释放后再启动 Web。"
  exit 1
fi

start_service "API" "$API_PID_FILE" "$LOG_DIR/api.log" ./scripts/start-api.sh
start_service "Web" "$WEB_PID_FILE" "$LOG_DIR/web.log" ./scripts/start-web.sh

echo "API: http://127.0.0.1:8000"
echo "Web: http://127.0.0.1:5173"
