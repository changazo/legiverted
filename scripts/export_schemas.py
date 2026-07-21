from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import BaseModel

from legiverted.models import (
    ArtifactRegistry,
    ChunkRecord,
    DoclingCoverage,
    NoteRecord,
    OCRRegionRecord,
    OrderDiagnosticRecord,
    PageRecord,
    ParagraphAssemblyRecord,
    ProcessingManifest,
    ProcessResult,
    ScopedQualityAssessment,
    SemanticBlockRecord,
    SemanticMappingRecord,
    TextBlock,
    VectorVisualRecord,
)

DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"
SCHEMA_ID_ROOT = "https://github.com/changazo/legiverted/raw/main/schemas"

LEGACY_SCHEMA_NAMES = (
    "chunk.schema.json",
    "manifest.schema.json",
    "page.schema.json",
    "process-result.schema.json",
    "text-block.schema.json",
)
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
V3_MODEL_SCHEMAS: dict[str, type[BaseModel]] = {
    "artifact-registry.schema.json": ArtifactRegistry,
    "chunk.schema.json": ChunkRecord,
    "docling-coverage.schema.json": DoclingCoverage,
    "manifest.schema.json": ProcessingManifest,
    "note.schema.json": NoteRecord,
    "ocr-region.schema.json": OCRRegionRecord,
    "order-diagnostic.schema.json": OrderDiagnosticRecord,
    "page.schema.json": PageRecord,
    "paragraph-assembly.schema.json": ParagraphAssemblyRecord,
    "process-result.schema.json": ProcessResult,
    "scoped-quality.schema.json": ScopedQualityAssessment,
    "semantic-block.schema.json": SemanticBlockRecord,
    "semantic-mapping.schema.json": SemanticMappingRecord,
    "text-block.schema.json": TextBlock,
    "vector-visual.schema.json": VectorVisualRecord,
}
V3_COPIED_V2_SCHEMAS = (
    "canonical-figure.schema.json",
    "canonical-table.schema.json",
)
V3_CUSTOM_SCHEMAS = (
    "processing-report.schema.json",
    "qa-report.schema.json",
)
V3_SCHEMA_NAMES = tuple(sorted((*V3_MODEL_SCHEMAS, *V3_COPIED_V2_SCHEMAS, *V3_CUSTOM_SCHEMAS)))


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


def _tighten_model_objects(value: Any) -> None:
    if isinstance(value, dict):
        if value.get("type") == "object" and isinstance(value.get("properties"), dict):
            value.setdefault("additionalProperties", False)
        for child in value.values():
            _tighten_model_objects(child)
    elif isinstance(value, list):
        for child in value:
            _tighten_model_objects(child)


def _set_numeric_bounds(schema: dict[str, Any]) -> None:
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return
    unit_interval = {
        "bbox_score",
        "confidence",
        "coverage_ratio",
        "image_area_ratio",
        "page_area_ratio",
        "risk_score",
        "role_confidence",
        "role_score",
        "rotated_text_overlap_ratio",
        "semantic_order_confidence",
        "sequence_score",
        "text_score",
        "total_score",
    }
    nonnegative = {
        name
        for name in properties
        if name.endswith("_count")
        or name.endswith("_index")
        or name in {"character_count", "source_char_start", "source_char_end"}
    }
    for name in unit_interval:
        definition = properties.get(name)
        if not isinstance(definition, dict):
            continue
        definition.setdefault("minimum", 0)
        definition.setdefault("maximum", 1)
    for name in nonnegative:
        definition = properties.get(name)
        if isinstance(definition, dict):
            definition.setdefault("minimum", 0)
    page_number = properties.get("page_number")
    if isinstance(page_number, dict):
        page_number.setdefault("minimum", 1)


def _model_schema(file_name: str, model: type[BaseModel]) -> dict[str, Any]:
    schema = model.model_json_schema(mode="serialization")
    schema["$schema"] = DRAFT_2020_12
    schema["$id"] = f"{SCHEMA_ID_ROOT}/v3/{file_name}"
    schema["additionalProperties"] = False
    schema["required"] = list(model.model_fields)
    _tighten_model_objects(schema)
    _set_numeric_bounds(schema)
    properties = schema.get("properties")
    assert isinstance(properties, dict)
    if "schema_version" in properties:
        properties["schema_version"] = {"const": "3.0", "default": "3.0"}
    if file_name == "ocr-region.schema.json":
        ocr_confidence = properties.get("confidence")
        if isinstance(ocr_confidence, dict):
            ocr_confidence["minimum"] = 0
            ocr_confidence["maximum"] = 100
        word_record = schema.get("$defs", {}).get("OCRWordRecord", {})
        if isinstance(word_record, dict):
            word_confidence = word_record.get("properties", {}).get("confidence")
            if isinstance(word_confidence, dict):
                word_confidence["minimum"] = 0
                word_confidence["maximum"] = 100
    if file_name == "process-result.schema.json":
        schema["oneOf"] = [
            {
                "properties": {
                    "citation_ready": {"const": True},
                    "ok": {"const": True},
                }
            },
            {
                "properties": {
                    "citation_ready": {"const": False},
                    "ok": {"const": False},
                }
            },
            {
                "properties": {
                    "citation_ready": {"type": "null"},
                    "ok": {"const": False},
                }
            },
        ]
    elif file_name == "semantic-block.schema.json":
        schema["anyOf"] = [
            {"properties": {"evidence_block_ids": {"minItems": 1}}},
            {"properties": {"ocr_region_ids": {"minItems": 1}}},
        ]
    elif file_name == "scoped-quality.schema.json":
        schema["allOf"] = [
            {
                "if": {"properties": {"scope": {"const": "page"}}},
                "then": {"properties": {"page_number": {"type": "integer", "minimum": 1}}},
            },
            {
                "if": {"properties": {"scope": {"const": "chunk"}}},
                "then": {"properties": {"chunk_id": {"type": "string", "minLength": 1}}},
            },
        ]
    elif file_name == "artifact-registry.schema.json":
        artifact = schema.get("$defs", {}).get("ArtifactRecord", {})
        if isinstance(artifact, dict):
            artifact_properties = artifact.get("properties", {})
            if isinstance(artifact_properties, dict):
                artifact_properties.get("sha256", {}).update({"pattern": "^[0-9a-f]{64}$"})
    return schema


def _quality_definition() -> dict[str, Any]:
    return {
        "additionalProperties": False,
        "properties": {
            "structurally_valid": {"type": "boolean"},
            "extraction_complete": {"type": "boolean"},
            "semantic_order_reliable": {"type": "boolean"},
            "citation_ready": {"type": "boolean"},
            "issue_ids": {"type": "array", "items": {"type": "string"}, "uniqueItems": True},
            "issue_codes": {"type": "array", "items": {"type": "string"}, "uniqueItems": True},
            "reasons": {"type": "array", "items": {"type": "string"}},
        },
        "required": [
            "structurally_valid",
            "extraction_complete",
            "semantic_order_reliable",
            "citation_ready",
            "issue_ids",
            "issue_codes",
            "reasons",
        ],
        "type": "object",
    }


def _qa_issue_definition() -> dict[str, Any]:
    return {
        "additionalProperties": False,
        "properties": {
            "issue_id": {"type": "string", "minLength": 1},
            "severity": {"enum": ["warning", "error"], "type": "string"},
            "code": {"type": "string", "minLength": 1},
            "message": {"type": "string", "minLength": 1},
            "dimension": {
                "enum": ["structural", "completeness", "semantic", "citation", "privacy"],
                "type": "string",
            },
            "scope": {
                "enum": ["document", "page", "chunk"],
                "type": "string",
            },
            "page_number": {"type": ["integer", "null"], "minimum": 1},
            "chunk_id": {"type": ["string", "null"]},
            "related_ids": {"type": "array", "items": {"type": "string"}, "uniqueItems": True},
            "evidence": {"type": "object"},
            "suggested_remediation": {"type": ["string", "null"]},
            "context": {"type": "object"},
        },
        "required": [
            "issue_id",
            "severity",
            "code",
            "message",
            "dimension",
            "scope",
            "page_number",
            "chunk_id",
            "related_ids",
            "evidence",
            "suggested_remediation",
            "context",
        ],
        "type": "object",
    }


def _qa_report_schema() -> dict[str, Any]:
    return {
        "$defs": {
            "issue": _qa_issue_definition(),
            "quality": _quality_definition(),
        },
        "$id": f"{SCHEMA_ID_ROOT}/v3/qa-report.schema.json",
        "$schema": DRAFT_2020_12,
        "additionalProperties": False,
        "oneOf": [
            {
                "properties": {
                    "citation_ready": {"const": True},
                    "ok": {"const": True},
                }
            },
            {
                "properties": {
                    "citation_ready": {"const": False},
                    "ok": {"const": False},
                }
            },
        ],
        "properties": {
            "schema_version": {"const": "3.0"},
            "ok": {"type": "boolean"},
            **_quality_definition()["properties"],
            "error_count": {"type": "integer", "minimum": 0},
            "warning_count": {"type": "integer", "minimum": 0},
            "issues": {"type": "array", "items": {"$ref": "#/$defs/issue"}},
            "quality_assessments": {
                "type": "array",
                "items": {"$ref": "scoped-quality.schema.json"},
            },
        },
        "required": [
            "schema_version",
            "ok",
            "structurally_valid",
            "extraction_complete",
            "semantic_order_reliable",
            "citation_ready",
            "issue_ids",
            "issue_codes",
            "reasons",
            "error_count",
            "warning_count",
            "issues",
            "quality_assessments",
        ],
        "title": "Legiverted content-quality report v3",
        "type": "object",
    }


def _processing_report_schema() -> dict[str, Any]:
    count_properties = {
        name: {"type": "integer", "minimum": 0}
        for name in (
            "pages",
            "blocks",
            "semantic_blocks",
            "chunks",
            "visual_assets",
            "vector_visuals",
            "canonical_figures",
            "canonical_tables",
            "semantic_mappings",
            "order_diagnostics",
            "paragraph_assemblies",
            "notes",
            "references",
            "footnotes",
        )
    }
    return {
        "$defs": {"quality": _quality_definition()},
        "$id": f"{SCHEMA_ID_ROOT}/v3/processing-report.schema.json",
        "$schema": DRAFT_2020_12,
        "additionalProperties": False,
        "properties": {
            "schema_version": {"const": "3.0"},
            "document_id": {"type": "string", "minLength": 1},
            "profile": {"type": "string", "minLength": 1},
            "ocr": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "document_level_decision": {"type": "boolean"},
                    "reason": {"type": "string"},
                    "native_character_counts": {
                        "type": "array",
                        "items": {"type": "integer", "minimum": 0},
                    },
                    "semantic_input_source": {"type": "string"},
                    "evidence_extraction_source": {"const": "native"},
                    "raster_risk_regions": {"type": "integer", "minimum": 0},
                    "ocr_regions_generated": {"type": "integer", "minimum": 0},
                },
                "required": [
                    "document_level_decision",
                    "reason",
                    "native_character_counts",
                    "semantic_input_source",
                    "evidence_extraction_source",
                    "raster_risk_regions",
                    "ocr_regions_generated",
                ],
            },
            "docling_coverage": {
                "anyOf": [
                    {"$ref": "docling-coverage.schema.json"},
                    {"type": "null"},
                ]
            },
            "semantic_order": {"type": "object"},
            "counts": {
                "type": "object",
                "additionalProperties": False,
                "properties": count_properties,
                "required": list(count_properties),
            },
            "visual_role_counts": {
                "type": "object",
                "additionalProperties": {"type": "integer", "minimum": 0},
            },
            "tools": {"type": "array", "items": {"type": "object"}},
            "quality": {"$ref": "#/$defs/quality"},
            "qa": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "error_count": {"type": "integer", "minimum": 0},
                    "warning_count": {"type": "integer", "minimum": 0},
                },
                "required": ["error_count", "warning_count"],
            },
            "quality_assessment_count": {"type": "integer", "minimum": 0},
        },
        "required": [
            "schema_version",
            "document_id",
            "profile",
            "ocr",
            "docling_coverage",
            "semantic_order",
            "counts",
            "visual_role_counts",
            "tools",
            "quality",
            "qa",
            "quality_assessment_count",
        ],
        "title": "Legiverted processing report v3",
        "type": "object",
    }


def _v3_schemas(schema_root: Path) -> dict[str, dict[str, Any]]:
    schemas = {
        file_name: _model_schema(file_name, model) for file_name, model in V3_MODEL_SCHEMAS.items()
    }
    for file_name in V3_COPIED_V2_SCHEMAS:
        schema = copy.deepcopy(_load_object(schema_root / "v2" / file_name))
        schema["$id"] = f"{SCHEMA_ID_ROOT}/v3/{file_name}"
        schemas[file_name] = schema
    schemas["qa-report.schema.json"] = _qa_report_schema()
    schemas["processing-report.schema.json"] = _processing_report_schema()
    return schemas


def _canonical_bytes(file_name: str, schema: dict[str, Any]) -> bytes:
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise SchemaExportError(f"Invalid Draft 2020-12 schema {file_name}: {exc}") from exc
    return (json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _retained_bytes(schema_root: Path) -> dict[Path, bytes]:
    retained: dict[Path, bytes] = {}
    for file_name in LEGACY_SCHEMA_NAMES:
        path = schema_root / file_name
        if not path.is_file():
            raise SchemaExportError(f"Retained schema-1.0 contract is missing: {path}")
        retained[path] = path.read_bytes()
    v2_root = schema_root / "v2"
    present_v2 = {path.name for path in v2_root.glob("*.schema.json")}
    if present_v2 != set(V2_SCHEMA_NAMES):
        raise SchemaExportError(
            "schemas/v2 contract set changed unexpectedly: "
            f"missing={sorted(set(V2_SCHEMA_NAMES) - present_v2)}, "
            f"unexpected={sorted(present_v2 - set(V2_SCHEMA_NAMES))}"
        )
    for file_name in V2_SCHEMA_NAMES:
        path = v2_root / file_name
        Draft202012Validator.check_schema(_load_object(path))
        retained[path] = path.read_bytes()
    return retained


def export_v3_schemas(repository_root: Path, *, check: bool) -> None:
    schema_root = repository_root / "schemas"
    retained = _retained_bytes(schema_root)
    destination = schema_root / "v3"
    desired = _v3_schemas(schema_root)
    if set(desired) != set(V3_SCHEMA_NAMES):
        raise SchemaExportError("Internal schema-3.0 contract list is inconsistent")
    if not destination.is_dir():
        if check:
            raise SchemaExportError(f"Schema-3.0 directory is missing: {destination}")
        destination.mkdir(parents=True, exist_ok=True)
    present = {path.name for path in destination.glob("*.schema.json")}
    unexpected = present - set(V3_SCHEMA_NAMES)
    if unexpected:
        raise SchemaExportError(f"Unexpected schemas/v3 contracts: {sorted(unexpected)}")
    stale: list[str] = []
    for file_name in V3_SCHEMA_NAMES:
        path = destination / file_name
        canonical = _canonical_bytes(file_name, desired[file_name])
        if path.is_file() and path.read_bytes() == canonical:
            continue
        if check:
            stale.append(file_name)
        else:
            path.write_bytes(canonical)
    if stale:
        raise SchemaExportError(
            "Missing or stale schemas/v3 files; run `make schemas`: " + ", ".join(stale)
        )
    for path, original in retained.items():
        if path.read_bytes() != original:
            raise SchemaExportError(f"Schema export modified retained contract: {path}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate and validate schema 3.0 while preserving v1/v2 byte-for-byte."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Fail instead of writing missing or stale schema-3.0 files.",
    )
    return parser


def main() -> int:
    args = _parser().parse_args()
    root = Path(__file__).resolve().parents[1]
    try:
        export_v3_schemas(root, check=bool(args.check))
    except (SchemaExportError, SchemaError) as exc:
        print(f"schema export failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
