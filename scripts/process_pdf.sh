#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 2 ]]; then
  echo "Usage: $0 INPUT_PDF OUTPUT_ROOT [PROFILE]" >&2
  exit 2
fi

REPO_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
UV_BIN=${UV:-uv}
PYTHON_RUN=("$UV_BIN" --project "$REPO_ROOT" run --locked python)

INPUT_PDF=$("${PYTHON_RUN[@]}" -c 'import pathlib,sys; print(pathlib.Path(sys.argv[1]).expanduser().resolve())' "$1")
OUTPUT_ROOT=$("${PYTHON_RUN[@]}" -c 'import pathlib,sys; print(pathlib.Path(sys.argv[1]).expanduser().resolve())' "$2")
PROFILE=${3:-strict-citation}

exec "$UV_BIN" --project "$REPO_ROOT" run --locked legiverted process \
  "$INPUT_PDF" \
  --output-root "$OUTPUT_ROOT" \
  --profile "$PROFILE" \
  --json
