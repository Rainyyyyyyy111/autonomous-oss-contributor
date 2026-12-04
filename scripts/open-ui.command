#!/bin/sh
# macOS Finder entry point; existing CLI commands and configuration are untouched.
set -eu
project_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
if [ -x "$project_root/.venv/bin/oss-contributor" ]; then
  exec "$project_root/.venv/bin/oss-contributor" ui --port 0 "$@"
elif command -v uv >/dev/null 2>&1; then
  exec uv run --project "$project_root" oss-contributor ui --port 0 "$@"
else
  printf '%s\n' '请先按项目 README 完成一次安装，然后重新打开此文件。' '需要 Python 3.12+ 与 uv。'
  read -r reply
fi
