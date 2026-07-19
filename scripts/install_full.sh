#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$REPO_ROOT"

SYNC_ARGS=(--extra ocr)
if [[ "${1:-}" == "--dev" ]]; then
  SYNC_ARGS+=(--group dev)
else
  SYNC_ARGS+=(--no-dev)
fi

uv sync "${SYNC_ARGS[@]}"
uv pip install -r requirements/docling.txt
