#!/bin/zsh
set -eu

SCRIPT_DIR=${0:A:h}
cd "$SCRIPT_DIR"

if [[ ! -x "$SCRIPT_DIR/.venv/bin/python" ]]; then
  print -u2 "Care4's repository-local environment is unavailable. Run the approved bootstrap first."
  exit 1
fi

export CARE4_DATA_ROOT="$SCRIPT_DIR/.care4/customer-demo"
exec "$SCRIPT_DIR/.venv/bin/python" "$SCRIPT_DIR/scripts/care4.py" customer-demo --port 8010 --open-browser
