from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import BaseModel

from legiverted.models import (
    ChunkRecord,
    OCRRegionRecord,
    PageRecord,
    ProcessingManifest,
    ProcessResult,
    SemanticBlockRecord,
    TextBlock,
)

DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"
V2_ID_ROOT = "https://github.com/changazo/legiverted/raw/main/schemas/v2"

# These checked-in contracts include stricter artifact constraints than a raw
# Pydantic export can express (canonical table spans, Docling coverage audit,
# QA issue structure, and cross-field readiness invariants).  This command
# canonicalizes and validates the complete set without ever writing the
# retained schema-1.0 files at schemas/*.schema.json.
V2_SCHEMA_NAMES = (
    "canonical-figure.schema.json",
    "canonical-table.schema.json",
    "chunk.schema.json",
    "docling-coverage.schema.json",
    "manifest.schema.json",
    "ocr-region.schema.json",
    "page.schema.json",
    "process-result.schema.json",
    "qa-report.schema.json",
    "semantic-block.schema.json",
    "text-block.schema.json",
)

MODEL_BACKED_SCHEMAS: dict[str, type[BaseModel]] = {
    "chunk.schema.json": ChunkRecord,
    "manifest.schema.json": ProcessingManifest,
    "ocr-region.schema.json": OCRRegionRecord,
    "page.schema.json": PageRecord,
    "process-result.schema.json": ProcessResult,
    "semantic-block.schema.json": SemanticBlockRecord,
    "text-block.schema.json": TextBlock,
}

LEGACY_SCHEMA_NAMES = (
    "chunk.schema.json",
    "manifest.schema.json",
    "page.schema.json",
    "process-result.schema.json",
    "text-block.schema.json",
)


class SchemaExportError(RuntimeError):
    """Raised when a checked-in schema is missing, stale, or invalid."""


def _load_object(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SchemaExportError(f"Cannot read JSON Schema {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise SchemaExportError(f"JSON Schema must be an object: {path}")
    return value


def _validate_model_fields(file_name: str, schema: dict[str, Any]) -> None:
    model = MODEL_BACKED_SCHEMAS.get(file_name)
    if model is None:
        return
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        raise SchemaExportError(f"{file_name} has no top-level properties object")
    model_fields = set(model.model_fields)
    schema_fields = set(properties)
    if schema_fields != model_fields:
        missing = sorted(model_fields - schema_fields)
        unexpected = sorted(schema_fields - model_fields)
        raise SchemaExportError(
            f"{file_name} does not match {model.__name__}: "
            f"missing={missing}, unexpected={unexpected}"
        )


def _canonical_bytes(file_name: str, schema: dict[str, Any]) -> bytes:
    schema["$schema"] = DRAFT_2020_12
    schema["$id"] = f"{V2_ID_ROOT}/{file_name}"
    _validate_model_fields(file_name, schema)
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise SchemaExportError(f"Invalid Draft 2020-12 schema {file_name}: {exc}") from exc
    return (
        json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def export_v2_schemas(repository_root: Path, *, check: bool) -> None:
    schema_root = repository_root / "schemas"
    destination = schema_root / "v2"
    if not destination.is_dir():
        if check:
            raise SchemaExportError(f"Schema-2.0 directory is missing: {destination}")
        destination.mkdir(parents=True, exist_ok=True)

    legacy_before: dict[str, bytes] = {}
    for file_name in LEGACY_SCHEMA_NAMES:
        path = schema_root / file_name
        if not path.is_file():
            raise SchemaExportError(f"Retained schema-1.0 contract is missing: {path}")
        legacy_before[file_name] = path.read_bytes()

    present = {path.name for path in destination.glob("*.schema.json")}
    expected = set(V2_SCHEMA_NAMES)
    if present != expected:
        raise SchemaExportError(
            "schemas/v2 must contain exactly the version-2 contract set: "
            f"missing={sorted(expected - present)}, unexpected={sorted(present - expected)}"
        )

    stale: list[str] = []
    for file_name in V2_SCHEMA_NAMES:
        path = destination / file_name
        canonical = _canonical_bytes(file_name, _load_object(path))
        if path.read_bytes() == canonical:
            continue
        if check:
            stale.append(file_name)
        else:
            path.write_bytes(canonical)

    if stale:
        raise SchemaExportError(
            "Non-canonical schemas/v2 files; run `make schemas`: " + ", ".join(stale)
        )

    for file_name, original in legacy_before.items():
        if (schema_root / file_name).read_bytes() != original:
            raise SchemaExportError(f"Schema export modified retained v1 contract: {file_name}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Canonicalize and validate all schema-2.0 contracts without modifying v1."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Fail instead of rewriting non-canonical schema-2.0 files.",
    )
    return parser


def main() -> int:
    args = _parser().parse_args()
    root = Path(__file__).resolve().parents[1]
    try:
        export_v2_schemas(root, check=bool(args.check))
    except SchemaExportError as exc:
        print(f"schema export failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
