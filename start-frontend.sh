#!/usr/bin/env bash
# Portable frontend starter for Linux / macOS: all paths are relative to this script.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT/frontend"

if [ ! -f "package.json" ]; then
  echo "[ERROR] frontend/package.json not found under $ROOT" >&2
  exit 1
fi
if ! command -v npm >/dev/null 2>&1; then
  echo "[ERROR] 未找到 Node.js / npm。请先安装 Node.js 20+ 后重试。" >&2
  exit 1
fi

if [ ! -f "node_modules/.bin/vite" ]; then
  echo "[首次运行] 正在安装前端依赖（需要联网，仅首次）..."
  if [ -f "package-lock.json" ]; then
    npm ci --no-audit --no-fund
  else
    npm install --no-audit --no-fund
  fi
fi

exec npm run dev -- --host 127.0.0.1 --port 5173 "$@"
