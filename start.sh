#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
echo "Starting Chisinau Lead Parser on http://127.0.0.1:8000 ..."
exec uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
