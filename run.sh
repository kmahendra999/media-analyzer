#!/usr/bin/env bash
# Start Media Analyzer on http://127.0.0.1:8765 (override with MEDIA_ANALYZER_PORT).
# First run installs the Python and JavaScript dependencies and builds the UI.
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x backend/.venv/bin/uvicorn ]; then
  python3 -m venv backend/.venv
  backend/.venv/bin/pip install --quiet --upgrade pip
  backend/.venv/bin/pip install --quiet -r backend/requirements.txt
fi
if [ ! -f frontend/dist/index.html ]; then
  (cd frontend && npm install --no-audit --no-fund && npm run build)
fi

cd backend
exec .venv/bin/uvicorn media_analyzer.main:app --host 127.0.0.1 --port "${MEDIA_ANALYZER_PORT:-8765}"
