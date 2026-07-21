from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker  # type: ignore[import-untyped]
from jsonschema.exceptions import ValidationError  # type: ignore[import-untyped]
from referencing import Registry, Resource

from legiverted.export.tables import CanonicalTable, TableCell
from legiverted.models import (
    BoundingBox,
    ChunkRecord,
    DoclingCoverage,
    OCRRegionRecord,
    PageRecord,
    ProcessingManifest,
    ProcessResult,
    QAIssue,
    QualitySummary,
    SemanticBlockRecord,
    TextBlock,
    ToolStatus,
)
from legiverted.reconcile.visuals import canonicalize_figures

SCHEMA_ROOT = Path(__file__).resolve().parents[2] / "schemas"
SCHEMA_V2 = SCHEMA_ROOT / "v2"


def _schemas() -> dict[str, dict[str, Any]]:
    return {
        path.name: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(SCHEMA_V2.glob("*.schema.json"))
    }


def _registry(schemas: dict[str, dict[str, Any]]) -> Registry:
    return Registry().with_resources(
        (schema["$id"], Resource.from_contents(schema)) for schema in schemas.values()
    )


def _validate(
    schema_name: str,
    instance: dict[str, Any],
    schemas: dict[str, dict[str, Any]],
) -> None:
    Draft202012Validator(
        schemas[schema_name],
        registry=_registry(schemas),
        format_checker=FormatChecker(),
    ).validate(instance)


def _resolve_schema(
    schema: dict[str, Any],
    root_schema: dict[str, Any],
    schemas: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    reference = schema.get("$ref")
    if not isinstance(reference, str):
        return schema, root_schema
    if reference.startswith("#/$defs/"):
        name = reference.removeprefix("#/$defs/")
        return root_schema["$defs"][name], root_schema
    target_name = reference.split("#", 1)[0]
    return schemas[target_name], schemas[target_name]


def _project_to_v2(
    value: Any,
    schema: dict[str, Any],
    root_schema: dict[str, Any],
    schemas: dict[str, dict[str, Any]],
) -> Any:
    schema, root_schema = _resolve_schema(schema, root_schema, schemas)
    if value is None:
        return None
    properties = schema.get("properties")
    if isinstance(value, dict) and isinstance(properties, dict):
        return {
            key: _project_to_v2(value[key], definition, root_schema, schemas)
            for key, definition in properties.items()
            if key in value and isinstance(definition, dict)
        }
    branches = schema.get("anyOf") or schema.get("oneOf")
    if isinstance(branches, list):
        for branch in branches:
            if not isinstance(branch, dict):
                continue
            resolved, branch_root = _resolve_schema(branch, root_schema, schemas)
            branch_type = resolved.get("type")
            if isinstance(value, dict) and (
                branch_type == "object" or isinstance(resolved.get("properties"), dict)
            ):
                return _project_to_v2(value, resolved, branch_root, schemas)
            if isinstance(value, list) and branch_type == "array":
                return _project_to_v2(value, resolved, branch_root, schemas)
    items = schema.get("items")
    if isinstance(value, list) and isinstance(items, dict):
        return [_project_to_v2(item, items, root_schema, schemas) for item in value]
    return value


def _figure_fixture() -> dict[str, Any]:
    result = canonicalize_figures(
        [
            {
                "asset_id": "SYNTHETIC-FIGURE",
                "source": "synthetic",
                "page_number": 1,
                "bbox": [72, 120, 540, 360],
                "sha256": "a" * 64,
                "path": "figures/synthetic.png",
            }
        ],
        [
            {
                "caption_id": "P0001-B0002",
                "page_number": 1,
                "text": "Figure 1. Synthetic data.",
                "bbox": [72, 370, 540, 395],
            }
        ],
        page_sizes={1: (612, 792)},
    )
    return dict(result.canonical_figures[0])


def _fixtures() -> dict[str, dict[str, Any]]:
    bbox = BoundingBox(x0=72, y0=72, x1=540, y1=104)
    block = TextBlock(
        block_id="P0001-B0001",
        page_number=1,
        block_index=0,
        bbox=bbox,
        text="Synthetic heading",
        physical_order_index=0,
        semantic_order_index=0,
        semantic_order_source="native_single_column",
        semantic_order_confidence=1.0,
        role="heading",
        role_confidence=1.0,
        docling_element_ids=["#/texts/0"],
    )
    page = PageRecord(
        page_index=0,
        page_number=1,
        pdf_page_label="1",
        width=612,
        height=792,
        raw_text=block.text,
        normalized_text=block.text,
        semantic_text=block.text,
        semantic_order_source="native_single_column",
        semantic_order_confidence=1.0,
        semantic_block_ids=["P0001-S0001"],
        character_count=len(block.text),
        blocks=[block],
        page_image_path="page_images/page_0001.png",
    )
    semantic = SemanticBlockRecord(
        semantic_block_id="P0001-S0001",
        page_number=1,
        semantic_order_index=0,
        semantic_order_source="native_single_column",
        semantic_order_confidence=1.0,
        physical_order_index=0,
        role="heading",
        role_confidence=1.0,
        text=block.text,
        evidence_block_ids=[block.block_id],
        evidence_bboxes=[bbox],
        docling_element_ids=["#/texts/0"],
        paragraph_id="PAR-0001",
    )
    ocr_region = OCRRegionRecord(
        region_id="P0001-OCRR0001",
        page_number=1,
        bbox=BoundingBox(x0=72, y0=150, x1=540, y1=500),
        source="embedded_image",
        source_asset_ids=["SYNTHETIC-FIGURE"],
        image_area_ratio=0.34,
        overlapping_native_chars=0,
        risk_score=0.88,
        screenshot_like=True,
        ocr_attempted=True,
        ocr_succeeded=True,
        text="Synthetic raster text",
        engine="tesseract",
        engine_version="5.5.0",
        languages=["eng"],
        confidence=91.2,
        parameters={"psm": 6, "dpi": 300},
        image_path="ocr_regions/P0001-OCRR0001.png",
    )
    chunk = ChunkRecord(
        chunk_id="fixture-P0001-C0001",
        document_id="fixture",
        page_number=1,
        pdf_page_label="1",
        block_ids=[block.block_id],
        semantic_block_ids=[semantic.semantic_block_id],
        block_bboxes={block.block_id: bbox.as_list()},
        semantic_order_sources=["native_single_column"],
        semantic_order_confidence=1.0,
        text=block.text,
        character_count=len(block.text),
        source_char_ranges=[
            {"semantic_block_id": semantic.semantic_block_id, "start": 0, "end": len(block.text)}
        ],
    )
    coverage_artifact = {
        "schema_version": "2.0",
        "physical_page_count": 1,
        "requested_pages": [1],
        "requested_range": [1, 1],
        "requested_page_count": 1,
        "pages_seen": [1],
        "missing_pages": [],
        "unexpected_pages": [],
        "coverage_ratio": 1.0,
        "page_coverage_complete": True,
        "complete": True,
        "provenance_item_count": 3,
        "conversion_status": "success",
        "version": "2.113.0",
        "configuration": {"page_range_strategy": "explicit_one_page_ranges"},
        "batch_results": [{"page_range": [1, 1], "status": "success", "error_count": 0}],
    }
    quality = QualitySummary(
        structurally_valid=True,
        extraction_complete=True,
        semantic_order_reliable=True,
        citation_ready=True,
    )
    manifest_coverage = DoclingCoverage(
        requested_pages=[1],
        requested_range=[1, 1],
        pages_seen=[1],
        coverage_ratio=1.0,
        complete=True,
        version="2.113.0",
        configuration={"page_range_strategy": "explicit_one_page_ranges"},
    )
    timestamp = datetime(2026, 7, 20, 18, 0, tzinfo=UTC)
    manifest = ProcessingManifest(
        pipeline_version="0.2.0",
        document_id="fixture",
        input_sha256="b" * 64,
        source_file_name="synthetic.pdf",
        output_directory=".",
        profile="strict-citation",
        command=["legiverted", "process", "synthetic.pdf", "--json"],
        started_at_utc=timestamp,
        completed_at_utc=timestamp,
        python_version="3.13.5",
        platform="synthetic",
        config={"record_absolute_paths": False},
        tools=[
            ToolStatus(
                name="docling",
                enabled=True,
                available=True,
                executed=True,
                version="2.113.0",
            )
        ],
        page_count=1,
        block_count=1,
        chunk_count=1,
        figure_count=1,
        visual_asset_count=1,
        canonical_figure_count=1,
        canonical_table_count=1,
        qa_error_count=0,
        qa_warning_count=0,
        primary_corpus="corpus/semantic_page_bounded.txt",
        exact_corpus="corpus/native_exact_page_bounded.txt",
        semantic_corpus="corpus/semantic_page_bounded.txt",
        source_pdf="source/original.pdf",
        docling_coverage=manifest_coverage,
        quality=quality,
    )
    table = CanonicalTable(
        table_id="TABLE-P0001-001",
        page_number=1,
        bbox=(72, 420, 540, 600),
        caption="Table 1. Synthetic values.",
        caption_id="P0001-B0003",
        caption_bbox=(72, 400, 540, 418),
        cells=(
            TableCell(0, 0, "Name", column_header=True),
            TableCell(0, 1, "Value", column_header=True),
            TableCell(1, 0, "alpha"),
            TableCell(1, 1, "1"),
        ),
        row_count=2,
        column_count=2,
        source_provenance=({"extractor": "synthetic"},),
        confidence=1.0,
    )
    issue = QAIssue(
        severity="warning",
        code="RASTER_TEXT_RISK",
        message="Synthetic risk fixture.",
        page_number=1,
        related_ids=[ocr_region.region_id],
        evidence={"risk_score": ocr_region.risk_score},
        suggested_remediation="Inspect the linked raster region.",
    )
    qa_report = {
        "schema_version": "2.0",
        "ok": False,
        "status": "degraded",
        "error_count": 0,
        "warning_count": 1,
        "structurally_valid": True,
        "extraction_complete": False,
        "semantic_order_reliable": True,
        "citation_ready": False,
        "issues": [issue.model_dump(mode="json")],
    }
    result = ProcessResult(
        ok=False,
        document_id="fixture",
        output_dir="C:/runtime/output/fixture",
        manifest="C:/runtime/output/fixture/manifest.json",
        primary_corpus="C:/runtime/output/fixture/corpus/semantic_page_bounded.txt",
        page_count=1,
        warning_count=1,
        structurally_valid=True,
        extraction_complete=False,
        semantic_order_reliable=True,
        citation_ready=False,
    )
    table_fixture = table.as_dict()
    table_fixture["exports"] = {
        "json": "canonical_tables/table-p0001-001.json",
        "markdown": "canonical_tables/table-p0001-001.md",
        "html": "canonical_tables/table-p0001-001.html",
        "csv": "canonical_tables/table-p0001-001.csv",
    }
    fixtures = {
        "manifest.schema.json": manifest.model_dump(mode="json"),
        "process-result.schema.json": result.model_dump(mode="json"),
        "page.schema.json": page.model_dump(mode="json"),
        "text-block.schema.json": block.model_dump(mode="json"),
        "chunk.schema.json": chunk.model_dump(mode="json"),
        "semantic-block.schema.json": semantic.model_dump(mode="json"),
        "ocr-region.schema.json": ocr_region.model_dump(mode="json"),
        "docling-coverage.schema.json": coverage_artifact,
        "canonical-figure.schema.json": _figure_fixture(),
        "canonical-table.schema.json": table_fixture,
        "qa-report.schema.json": qa_report,
    }
    fixtures["manifest.schema.json"]["schema_version"] = "2.0"
    fixtures["process-result.schema.json"]["schema_version"] = "2.0"
    schemas = _schemas()
    return {
        name: _project_to_v2(value, schemas[name], schemas[name], schemas)
        for name, value in fixtures.items()
    }


def test_every_v2_schema_is_draft_2020_12_and_has_a_synthetic_fixture() -> None:
    schemas = _schemas()
    fixtures = _fixtures()
    assert schemas.keys() == fixtures.keys()
    for name, schema in schemas.items():
        assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        assert schema["$id"].endswith(f"/schemas/v2/{name}")
        Draft202012Validator.check_schema(schema)


def test_all_v2_synthetic_artifacts_validate() -> None:
    schemas = _schemas()
    for schema_name, fixture in _fixtures().items():
        _validate(schema_name, fixture, schemas)


@pytest.mark.parametrize(  # type: ignore[untyped-decorator]
    ("schema_name", "mutation"),
    [
        ("manifest.schema.json", lambda value: value.__setitem__("schema_version", "1.0")),
        ("process-result.schema.json", lambda value: value.__setitem__("schema_version", "1.0")),
        ("semantic-block.schema.json", lambda value: value.__setitem__("evidence_block_ids", [])),
        ("ocr-region.schema.json", lambda value: value.__setitem__("risk_score", 1.5)),
        ("canonical-table.schema.json", lambda value: value["cells"][0].pop("row_span")),
        ("qa-report.schema.json", lambda value: value["issues"][0].pop("evidence")),
        ("chunk.schema.json", lambda value: value.__setitem__("page_number", 0)),
    ],
)
def test_v2_contracts_reject_malformed_artifacts(
    schema_name: str,
    mutation: Any,
) -> None:
    schemas = _schemas()
    malformed = copy.deepcopy(_fixtures()[schema_name])
    mutation(malformed)
    with pytest.raises(ValidationError):
        _validate(schema_name, malformed, schemas)


@pytest.mark.parametrize(  # type: ignore[untyped-decorator]
    ("ok", "citation_ready"),
    [(True, True), (False, False), (False, None)],
)
def test_process_result_ok_matches_citation_readiness(
    ok: bool,
    citation_ready: bool | None,
) -> None:
    schemas = _schemas()
    fixture = copy.deepcopy(_fixtures()["process-result.schema.json"])
    fixture["ok"] = ok
    fixture["citation_ready"] = citation_ready
    _validate("process-result.schema.json", fixture, schemas)


@pytest.mark.parametrize(  # type: ignore[untyped-decorator]
    ("ok", "citation_ready"),
    [(True, False), (False, True), (True, None)],
)
def test_process_result_rejects_contradictory_readiness(
    ok: bool,
    citation_ready: bool | None,
) -> None:
    schemas = _schemas()
    fixture = copy.deepcopy(_fixtures()["process-result.schema.json"])
    fixture["ok"] = ok
    fixture["citation_ready"] = citation_ready
    with pytest.raises(ValidationError):
        _validate("process-result.schema.json", fixture, schemas)
    with pytest.raises(ValueError, match="citation_ready"):
        ProcessResult(ok=ok, citation_ready=citation_ready)


def test_qa_report_rejects_ok_readiness_mismatch() -> None:
    schemas = _schemas()
    fixture = copy.deepcopy(_fixtures()["qa-report.schema.json"])
    fixture["ok"] = not fixture["citation_ready"]
    with pytest.raises(ValidationError):
        _validate("qa-report.schema.json", fixture, schemas)


def test_unversioned_v1_schemas_remain_available() -> None:
    expected = {
        "manifest.schema.json",
        "process-result.schema.json",
        "page.schema.json",
        "text-block.schema.json",
        "chunk.schema.json",
    }
    assert expected <= {path.name for path in SCHEMA_ROOT.glob("*.schema.json")}
    for name in expected:
        schema = json.loads((SCHEMA_ROOT / name).read_text(encoding="utf-8"))
        assert "/schemas/" in schema["$id"]
        assert "/schemas/v2/" not in schema["$id"]


def test_schema_export_is_idempotent_and_never_modifies_v1() -> None:
    legacy = sorted(SCHEMA_ROOT.glob("*.schema.json"))
    v2 = sorted(SCHEMA_V2.glob("*.schema.json"))
    legacy_before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in legacy}
    v2_before = {path.name: path.read_bytes() for path in v2}
    script = SCHEMA_ROOT.parent / "scripts" / "export_schemas.py"

    subprocess.run([sys.executable, str(script)], check=True)
    subprocess.run([sys.executable, str(script), "--check"], check=True)

    assert {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in legacy
    } == legacy_before
    assert {path.name: path.read_bytes() for path in v2} == v2_before
