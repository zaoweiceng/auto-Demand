#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PID_FILE="$ROOT_DIR/.autodemand/dev.pid"

read_pid() {
  local key="$1"
  local value
  value="$(grep -E "^${key}=[0-9]+$" "$PID_FILE" 2>/dev/null | tail -n 1 | cut -d= -f2 || true)"
  printf '%s' "$value"
}

stop_pid() {
  local name="$1"
  local pid="${2:-}"
  if [[ -z "$pid" ]]; then
    return
  fi
  if kill -0 "$pid" >/dev/null 2>&1; then
    echo "停止 $name 服务（PID $pid）..."
    kill "$pid" >/dev/null 2>&1 || true
    for _ in {1..20}; do
      if ! kill -0 "$pid" >/dev/null 2>&1; then
        return
      fi
      sleep 0.2
    done
    echo "$name 服务未及时退出，发送强制停止信号..."
    kill -9 "$pid" >/dev/null 2>&1 || true
  else
    echo "$name 服务未在运行（PID ${pid}）。"
  fi
}

if [[ ! -f "$PID_FILE" ]]; then
  echo "没有找到由脚本管理的 AutoDemand 开发服务。"
  exit 0
fi

API_PID="$(read_pid API_PID)"
WEB_PID="$(read_pid WEB_PID)"
stop_pid "Web" "${WEB_PID:-}"
stop_pid "API" "${API_PID:-}"
rm -f "$PID_FILE"
echo "AutoDemand 开发服务已停止。"
