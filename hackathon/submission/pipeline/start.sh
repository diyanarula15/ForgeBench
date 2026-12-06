#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

if [ ! -x ".venv/bin/forge" ]; then
  echo "ERROR: .venv not initialized. Run ./setup.sh first." >&2
  exit 1
fi

# Generate an ephemeral local operator token if none is configured in the environment.
if [ -z "${FORGEBENCH_OPERATOR_TOKEN:-}" ]; then
  export FORGEBENCH_OPERATOR_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')"
  echo "Generated ephemeral local FORGEBENCH_OPERATOR_TOKEN (not persisted to disk):"
  echo "  FORGEBENCH_OPERATOR_TOKEN=${FORGEBENCH_OPERATOR_TOKEN}"
  echo "Paste this token into the Control Plane header to unlock Operator views (references, Arena, holdout)."
fi

export FORGEBENCH_API_HOST="${FORGEBENCH_API_HOST:-127.0.0.1}"
export FORGEBENCH_API_PORT="${FORGEBENCH_API_PORT:-8000}"

echo "Starting ForgeBench API on http://${FORGEBENCH_API_HOST}:${FORGEBENCH_API_PORT}"
.venv/bin/forge serve --host "$FORGEBENCH_API_HOST" --port "$FORGEBENCH_API_PORT" &
API_PID=$!

cleanup() {
  kill "$API_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

if command -v npm >/dev/null 2>&1 && [ -d "frontend/node_modules" ]; then
  echo "Starting ForgeBench Dashboard on http://127.0.0.1:5173"
  (cd frontend && npm run dev)
else
  echo "Frontend dependencies missing; serving API only. Press Ctrl+C to stop."
  wait "$API_PID"
fi
