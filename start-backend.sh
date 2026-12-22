#!/usr/bin/env bash
# Portable backend starter for Linux / macOS: all paths are relative to this script.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if [ ! -f "$ROOT/backend/run.py" ]; then
  echo "[ERROR] backend/run.py not found under $ROOT" >&2
  exit 1
fi

if [ ! -x "$ROOT/.venv/bin/python" ]; then
  echo "[首次运行] 未检测到 .venv，正在当前项目目录创建 Python 虚拟环境..."
  if [ -n "${PYTHON:-}" ]; then
    PYTHON_BIN="$PYTHON"
  elif command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="python3"
  elif command -v python >/dev/null 2>&1; then
    PYTHON_BIN="python"
  else
    echo "[ERROR] 未找到 Python 3。请先安装 Python 3.10+，或设置 PYTHON 指向 python 解释器后重试。" >&2
    exit 1
  fi
  "$PYTHON_BIN" -m venv "$ROOT/.venv"
fi

VPY="$ROOT/.venv/bin/python"
if ! "$VPY" -c "import fastapi, uvicorn, pydantic, pydantic_settings, multipart, httpx, pypdf, docx, numpy" >/dev/null 2>&1; then
  echo "[首次运行] 正在安装后端依赖（需要联网，仅首次）..."
  "$VPY" -m pip install --disable-pip-version-check --timeout 120 --retries 5 -r "$ROOT/backend/requirements.txt"
fi

if [ ! -f "$ROOT/backend/.env" ] && [ -f "$ROOT/backend/.env.example" ]; then
  cp "$ROOT/backend/.env.example" "$ROOT/backend/.env"
  echo "[提示] 已生成 backend/.env（默认模拟模式）。如需真实 AI，请填写 LLM_API_KEY，把 LLM_MOCK 改为 false 后重启后端。"
fi

cd "$ROOT/backend"
exec "$VPY" "$ROOT/backend/run.py" --restart "$@"
