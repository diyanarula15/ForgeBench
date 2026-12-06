#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN=""
for candidate in /opt/homebrew/bin/python3.12 python3.12 python3.11 python3; do
  if command -v "$candidate" >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v "$candidate")"
    break
  fi
done

if [ -z "$PYTHON_BIN" ]; then
  echo "ERROR: Python 3.11+ is required." >&2
  exit 1
fi

echo "Using Python: $($PYTHON_BIN --version)"
if [ ! -d ".venv" ]; then
  "$PYTHON_BIN" -m venv .venv
fi

.venv/bin/pip install --upgrade pip wheel >/dev/null
.venv/bin/pip install -r requirements.lock >/dev/null
.venv/bin/pip install --no-deps -e . >/dev/null
if [ "${1:-}" = "--dev" ]; then
  echo "Installing reproducible development & browser E2E dependencies..."
  .venv/bin/pip install -e ".[dev]" >/dev/null
fi

if command -v npm >/dev/null 2>&1 && [ -d "frontend" ]; then
  echo "Installing frontend dependencies..."
  (cd frontend && npm install --no-audit --no-fund >/dev/null)
else
  echo "WARNING: npm not found; skipping frontend install."
fi

echo "Verifying ForgeBench runtime health..."
.venv/bin/forge health
echo "Setup complete. Run ./start.sh to launch the local control plane and dashboard."
