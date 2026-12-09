#!/usr/bin/env bash
# Fabric7: one-command start (macOS / Linux).   ./start.sh
# First run installs dependencies and builds the Relate store (a few minutes); later runs start in seconds.
# Needs Python 3.11+ and Node 20.9+. No Docker and no database server: Relate is embedded in the backend.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
PY="$ROOT/backend/.venv/bin/python"

# Check the toolchain first, so a missing or old tool fails here with a clear message.
SYS_PY=""
for c in python3.13 python3.12 python3.11 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
    SYS_PY="$c"; break
  fi
done
if [ -z "$SYS_PY" ]; then
  echo "Fabric7 needs Python 3.11 or newer (found: $(python3 --version 2>&1 || echo none))."
  echo "  macOS: brew install python@3.12    Ubuntu/Debian: sudo apt install python3 python3-venv"
  exit 1
fi
if ! command -v node >/dev/null 2>&1 || ! node -e 'const [a,b]=process.versions.node.split(".").map(Number); process.exit(a>20||(a===20&&b>=9)?0:1)'; then
  echo "Fabric7 needs Node.js 20.9 or newer (found: $(command -v node >/dev/null 2>&1 && node --version || echo none)). Get it from https://nodejs.org"
  exit 1
fi
if [ ! -x "$PY" ] && ! "$SYS_PY" -c 'import ensurepip' 2>/dev/null; then
  echo "Python's venv module is missing. Ubuntu/Debian: sudo apt install python3-venv"
  exit 1
fi
echo "Using $("$SYS_PY" --version) and Node $(node --version)"

echo "1/4  Backend dependencies (Relate is the relate-db package)"
[ -x "$PY" ] || "$SYS_PY" -m venv "$ROOT/backend/.venv"
# A slow link to PyPI can stall a download midway, which pip's own retries do not cover: try the whole
# install up to three times (finished downloads are cached), then stop with a clear message.
ok=""
for attempt in 1 2 3; do
  if "$PY" -m pip install -q --default-timeout=60 --retries 8 -r "$ROOT/backend/requirements.txt"; then ok=1; break; fi
  echo "     Package download interrupted (attempt $attempt of 3); trying again ..."
done
if [ -z "$ok" ]; then
  echo "Installing the backend packages failed (often a slow or blocked connection to pypi.org). Run ./start.sh again."
  exit 1
fi

echo "2/4  Data"
cd "$ROOT/backend"
[ -f "$ROOT/data/cables.geojson" ] || "$PY" -m app.ingestion.fetch_telegeography
[ -f "$ROOT/data/graph/topology.json" ] || "$PY" -m app.ingestion.import_telegeography --no-load
# The backend's start-up self-check builds the Relate store in data/store/fabric7 and seeds the workloads when needed.

echo "3/4  Frontend"
cd "$ROOT/frontend"
[ -d node_modules ] || npm ci --no-audit --no-fund --loglevel=error
[ -f .next/BUILD_ID ] || npm run build

echo "4/4  Starting servers (Ctrl+C stops both)"
(cd "$ROOT/backend" && "$PY" -m uvicorn app.main:app --port 8010) &
(cd "$ROOT/frontend" && npm start) &
trap 'kill 0' INT TERM
echo "Fabric7: http://localhost:3000   API: http://localhost:8010   MCP: http://localhost:8010/mcp"
wait
