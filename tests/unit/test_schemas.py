from __future__ import annotations

import json
from pathlib import Path


def test_versioned_json_schemas_are_valid_json() -> None:
    schema_dir = Path(__file__).resolve().parents[2] / "schemas"
    schemas = sorted(schema_dir.glob("*.schema.json"))
    assert schemas
    for path in schemas:
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        assert payload["$id"].endswith(path.name)
        assert payload["type"] == "object"
