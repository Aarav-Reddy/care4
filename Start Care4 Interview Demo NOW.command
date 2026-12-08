#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
case "$SCRIPT_DIR" in
  ""|"/")
    printf '%s\n' "Care4 interview launcher could not resolve its repository directory." >&2
    exit 1
    ;;
esac

CARE4_PYTHON="$SCRIPT_DIR/.venv/bin/python"
if [ ! -x "$CARE4_PYTHON" ]; then
  printf '%s\n' "Care4's repository-local environment is unavailable; use the normal setup before the interview." >&2
  exit 1
fi

export CARE4_DATA_ROOT="$SCRIPT_DIR/.care4/interview-demo"
printf '%s\n' "Care4 interview-only launcher • local synthetic data • no release claim"
exec "$CARE4_PYTHON" "$SCRIPT_DIR/scripts/care4.py" interview-demo-now --open-browser
