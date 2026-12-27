#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

export PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True

if [ -x "$SCRIPT_DIR/.venv/bin/python" ]; then
  exec "$SCRIPT_DIR/.venv/bin/python" "$SCRIPT_DIR/desktop/launcher.py" "$@"
else
  exec python3 "$SCRIPT_DIR/desktop/launcher.py" "$@"
fi
