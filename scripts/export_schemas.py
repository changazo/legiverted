from __future__ import annotations

import json
from pathlib import Path

from legiverted.models import ChunkRecord, PageRecord, ProcessingManifest, ProcessResult, TextBlock

SCHEMAS = {
    "chunk.schema.json": ChunkRecord,
    "manifest.schema.json": ProcessingManifest,
    "page.schema.json": PageRecord,
    "process-result.schema.json": ProcessResult,
    "text-block.schema.json": TextBlock,
}


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    destination = root / "schemas"
    destination.mkdir(parents=True, exist_ok=True)
    for file_name, model in SCHEMAS.items():
        schema = model.model_json_schema()
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        schema["$id"] = f"https://github.com/changazo/legiverted/raw/main/schemas/{file_name}"
        (destination / file_name).write_text(
            json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
