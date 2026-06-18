#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

need_command() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "缺少命令：$1，请先安装后再启动。"
    exit 1
  fi
}

need_command uv

cd "$ROOT_DIR"

echo "执行数据库迁移..."
uv run --project apps/api alembic -c apps/api/alembic.ini upgrade head

echo "前台启动 API 服务：http://127.0.0.1:8000"
exec uv run --project apps/api uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
