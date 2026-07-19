#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 2 ]]; then
  echo "Usage: $0 INPUT_PDF OUTPUT_ROOT [PROFILE]" >&2
  exit 2
fi

PYTHON_BIN=${PYTHON:-python3}
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  PYTHON_BIN=python
fi

INPUT_PDF=$("$PYTHON_BIN" -c 'import pathlib,sys; print(pathlib.Path(sys.argv[1]).expanduser().resolve())' "$1")
OUTPUT_ROOT=$("$PYTHON_BIN" -c 'import pathlib,sys; print(pathlib.Path(sys.argv[1]).expanduser().resolve())' "$2")
PROFILE=${3:-strict-citation}
REPO_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

exec uv --project "$REPO_ROOT" run legiverted process \
  "$INPUT_PDF" \
  --output-root "$OUTPUT_ROOT" \
  --profile "$PROFILE" \
  --json
