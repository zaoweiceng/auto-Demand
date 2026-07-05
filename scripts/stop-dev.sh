#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STATE_DIR="$ROOT_DIR/.autodemand"
PID_FILES=("$STATE_DIR/api.pid" "$STATE_DIR/web.pid")

stop_pid_file() {
  local pid_file="$1"
  local name
  name="$(basename "$pid_file" .pid)"

  if [[ ! -f "$pid_file" ]]; then
    echo "$name 未记录 PID。"
    return
  fi

  local pid
  pid="$(cat "$pid_file")"
  if [[ -z "$pid" ]]; then
    rm -f "$pid_file"
    echo "$name PID 为空，已清理。"
    return
  fi

  if kill -0 "$pid" >/dev/null 2>&1; then
    echo "停止 $name，PID $pid。"
    kill "$pid" >/dev/null 2>&1 || true
    for _ in {1..20}; do
      if ! kill -0 "$pid" >/dev/null 2>&1; then
        break
      fi
      sleep 0.2
    done
    if kill -0 "$pid" >/dev/null 2>&1; then
      kill -9 "$pid" >/dev/null 2>&1 || true
    fi
  else
    echo "$name 进程不存在，清理 PID。"
  fi

  rm -f "$pid_file"
}

for pid_file in "${PID_FILES[@]}"; do
  stop_pid_file "$pid_file"
done
