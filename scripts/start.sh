#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

echo "==> Syncing Python dependencies with uv..."
uv sync --quiet

if [[ ! -d "frontend/dist" || "${1:-}" == "--rebuild" ]]; then
  echo "==> Building React + Leaflet frontend..."
  (cd frontend && npm install --silent && npm run build)
fi

echo "==> Starting Storm Desk on http://localhost:8000 ..."
exec uv run uvicorn backend.app:app --host 0.0.0.0 --port 8000
