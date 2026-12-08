#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
case "$SCRIPT_DIR" in
  ""|"/")
    printf '%s\n' "Care4 launcher could not resolve its repository directory." >&2
    exit 1
    ;;
esac

export CARE4_DATA_ROOT="$SCRIPT_DIR/.care4/interview-demo"
if [ -x "$SCRIPT_DIR/.venv/bin/python" ]; then
  CARE4_PYTHON="$SCRIPT_DIR/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  CARE4_PYTHON=$(command -v python3)
else
  printf '%s\n' "Care4 needs Python 3.11–3.14 for initial local setup." >&2
  exit 1
fi

if ! "$CARE4_PYTHON" -c 'import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] < (3, 15) else 1)' >/dev/null 2>&1; then
  printf '%s\n' "Care4 needs Python 3.11–3.14; the selected local Python is unsupported." >&2
  exit 1
fi

exec "$CARE4_PYTHON" "$SCRIPT_DIR/scripts/care4.py" demo --open-browser
