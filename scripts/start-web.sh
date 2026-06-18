#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

need_command() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "缺少命令：$1，请先安装后再启动。"
    exit 1
  fi
}

need_command pnpm

cd "$ROOT_DIR"

echo "前台启动 Web 服务：http://127.0.0.1:5173"
exec pnpm --dir apps/web dev
