#!/usr/bin/env bash
set -euo pipefail
cd /app
git apply --check /solution/patch.diff
git apply /solution/patch.diff
