#!/usr/bin/env bash
# Fabric7: one-command start (macOS / Linux).   ./start.sh
# First run installs dependencies and builds the Relate store (a few minutes); later runs start in seconds.
# Needs Python 3.10+ and Node 20+. No Docker and no database server: Relate is embedded in the backend.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
PY="$ROOT/backend/.venv/bin/python"

echo "1/4  Backend dependencies (Relate is the relate-db package)"
[ -x "$PY" ] || python3 -m venv "$ROOT/backend/.venv"
"$PY" -m pip install -q -r "$ROOT/backend/requirements.txt"

echo "2/4  Data"
cd "$ROOT/backend"
[ -f "$ROOT/data/cables.geojson" ] || "$PY" -m app.ingestion.fetch_telegeography
[ -f "$ROOT/data/graph/topology.json" ] || "$PY" -m app.ingestion.import_telegeography --no-load
# The backend's start-up self-check builds the Relate store in data/store/fabric7 and seeds the workloads when needed.

echo "3/4  Frontend"
cd "$ROOT/frontend"
[ -d node_modules ] || npm install --no-audit --no-fund
[ -f .next/BUILD_ID ] || npm run build

echo "4/4  Starting servers (Ctrl+C stops both)"
(cd "$ROOT/backend" && "$PY" -m uvicorn app.main:app --port 8010) &
(cd "$ROOT/frontend" && npm start) &
trap 'kill 0' INT TERM
echo "Fabric7: http://localhost:3000   API: http://localhost:8010   MCP: http://localhost:8010/mcp"
wait
