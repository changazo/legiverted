from __future__ import annotations

import copy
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
    ArtifactRecord,
    ArtifactRegistry,
    BoundingBox,
    ChunkRecord,
    DoclingCoverage,
    NoteRecord,
    OCRRegionRecord,
    OCRWordRecord,
    OrderDiagnosticRecord,
    PageRecord,
    ParagraphAssemblyRecord,
    ParagraphSegmentRecord,
    PictureClassificationPredictionRecord,
    PictureClassificationProvenanceRecord,
    PictureClassificationRecord,
    ProcessingManifest,
    ProcessResult,
    QAIssue,
    QualitySummary,
    ScopedQualityAssessment,
    SemanticBlockRecord,
    SemanticMappingRecord,
    TextBlock,
    ToolStatus,
    VectorVisualRecord,
)
from legiverted.reconcile.visuals import canonicalize_figures

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_ROOT = REPOSITORY_ROOT / "schemas"
SCHEMA_V3 = SCHEMA_ROOT / "v3"


def _schemas() -> dict[str, dict[str, Any]]:
    return {
        path.name: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(SCHEMA_V3.glob("*.schema.json"))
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


def _canonical_figure_fixture() -> dict[str, Any]:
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


def _canonical_table_fixture() -> dict[str, Any]:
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
    fixture = table.as_dict()
    fixture["exports"] = {
        "json": "tables/canonical/table-p0001-001.json",
        "markdown": "tables/canonical/table-p0001-001.md",
        "html": "tables/canonical/table-p0001-001.html",
        "csv": "tables/canonical/table-p0001-001.csv",
    }
    return fixture


def _picture_classification_fixture() -> dict[str, Any]:
    return PictureClassificationRecord(
        classification_id="PICCLS-P0001-0001",
        page_number=1,
        bbox=BoundingBox(x0=72, y0=120, x1=540, y1=360),
        source_element_id="#/pictures/0",
        source_provenance=[
            PictureClassificationProvenanceRecord(
                page_number=1,
                bbox=BoundingBox(x0=72, y0=120, x1=540, y1=360),
                coordinate_origin="TOPLEFT_PHYSICAL",
                docling_bbox=BoundingBox(x0=72, y0=672, x1=540, y1=432),
                docling_coordinate_origin="BOTTOMLEFT",
                docling_charspan=(0, 24),
            )
        ],
        picture_classifications=[
            PictureClassificationPredictionRecord(
                classification_label="diagram",
                confidence=0.96,
                classifier_id="local/picture-classifier@fixture-revision",
            )
        ],
        raw_asset_id="SYNTHETIC-FIGURE",
        raw_asset_link_method="docling_self_ref",
        canonical_figure_id="FIG-P0001-001",
        canonical_figure_link_method="raw_asset_membership",
        link_confidence=1.0,
        provenance_resolved=True,
    ).model_dump(mode="json")


def _fixtures() -> dict[str, dict[str, Any]]:
    box = BoundingBox(x0=72, y0=72, x1=540, y1=104)
    block = TextBlock(
        block_id="P0001-B0001",
        page_number=1,
        block_index=0,
        bbox=box,
        text="Synthetic heading",
        physical_order_index=0,
        semantic_order_index=0,
        semantic_order_source="native_single_column",
        semantic_order_confidence=1.0,
        role="heading",
        role_confidence=1.0,
        docling_element_ids=["#/texts/0"],
    )
    page_quality = ScopedQualityAssessment(
        assessment_id="QUALITY-P0001",
        scope="page",
        page_number=1,
        structurally_valid=True,
        extraction_complete=True,
        semantic_order_reliable=True,
        citation_ready=True,
    )
    chunk_quality = ScopedQualityAssessment(
        assessment_id="QUALITY-C0001",
        scope="chunk",
        page_number=1,
        chunk_id="fixture-P0001-C0001",
        structurally_valid=True,
        extraction_complete=True,
        semantic_order_reliable=True,
        citation_ready=True,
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
        semantic_order_sources=["native_single_column"],
        semantic_order_confidence=1.0,
        semantic_block_ids=["P0001-S0001"],
        semantic_mapping_ids=["P0001-MAP0001"],
        character_count=len(block.text),
        blocks=[block],
        page_image_path="page_images/page_0001.png",
        quality=page_quality,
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
        evidence_bboxes=[box],
        docling_element_ids=["#/texts/0"],
        semantic_mapping_ids=["P0001-MAP0001"],
        paragraph_id="PAR-0001-0001",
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
        words=[
            OCRWordRecord(
                text="Synthetic",
                confidence=93.0,
                bbox=BoundingBox(x0=80, y0=160, x1=180, y1=185),
            )
        ],
        image_path="ocr_regions/P0001-OCRR0001.png",
        cache_key="c" * 64,
        cache_hit=False,
        source_image_sha256="d" * 64,
        preprocessing={"autocontrast": True, "scale": 1.5},
    )
    chunk = ChunkRecord(
        chunk_id="fixture-P0001-C0001",
        document_id="fixture",
        page_number=1,
        pdf_page_label="1",
        block_ids=[block.block_id],
        semantic_block_ids=[semantic.semantic_block_id],
        block_bboxes={block.block_id: box.as_list()},
        semantic_order_sources=["native_single_column"],
        semantic_order_confidence=1.0,
        paragraph_ids=["PAR-0001-0001"],
        text=block.text,
        character_count=len(block.text),
        source_char_ranges=[
            {
                "semantic_block_id": semantic.semantic_block_id,
                "start": 0,
                "end": len(block.text),
            }
        ],
        quality=chunk_quality,
    )
    mapping = SemanticMappingRecord(
        mapping_id="P0001-MAP0001",
        page_number=1,
        relation="one_to_one",
        status="matched",
        evidence_block_ids=[block.block_id],
        docling_element_ids=["#/texts/0"],
        text_score=1.0,
        bbox_score=1.0,
        role_score=1.0,
        sequence_score=1.0,
        total_score=1.0,
        confidence=1.0,
        reason="globally_selected_sequence_aware_candidate",
    )
    diagnostic = OrderDiagnosticRecord(
        diagnostic_id="P0001-ORDER-0001",
        page_number=1,
        code="ORDER_SOURCE_NATIVE_SINGLE_COLUMN",
        region_id="P0001-R001",
        from_semantic_block_id=semantic.semantic_block_id,
        confidence=1.0,
        reason="Single-column geometry is unambiguous.",
    )
    assembly = ParagraphAssemblyRecord(
        paragraph_id="PAR-0001-0001",
        page_numbers=[1],
        segments=[
            ParagraphSegmentRecord(
                page_number=1,
                semantic_block_id=semantic.semantic_block_id,
                evidence_block_ids=[block.block_id],
                bboxes=[box],
                text=semantic.text,
                source_char_start=0,
                source_char_end=len(semantic.text),
            )
        ],
        text=semantic.text,
        confidence=1.0,
        signals=["synthetic_fixture"],
    )
    note = NoteRecord(
        note_id="NOTE-0001",
        note_class="scholarly_footnote",
        text="Synthetic scholarly note.",
        marker="1",
        page_number=1,
        bbox=BoundingBox(x0=72, y0=700, x1=540, y1=730),
        anchor_semantic_block_id=semantic.semantic_block_id,
        evidence_block_ids=[block.block_id],
        grobid_element_ids=["note_1"],
        source="reconciled",
        confidence=0.95,
    )
    vector = VectorVisualRecord(
        vector_visual_id="P0001-VEC0001",
        page_number=1,
        bbox=BoundingBox(x0=72, y0=200, x1=540, y1=500),
        drawing_indices=[0, 1],
        drawing_count=2,
        primitive_count=12,
        page_area_ratio=0.29,
        confidence=0.9,
    )
    coverage = DoclingCoverage(
        physical_page_count=1,
        requested_pages=[1],
        requested_range=[1, 1],
        requested_page_count=1,
        pages_seen=[1],
        coverage_ratio=1.0,
        page_coverage_complete=True,
        complete=True,
        provenance_item_count=3,
        conversion_status="success",
        version="2.113.0",
        configuration={"page_batch_size": 1},
        batch_results=[{"page_range": [1, 1], "status": "success"}],
        reliable_pages=[1],
        cache_key="e" * 64,
    )
    quality = QualitySummary(
        structurally_valid=True,
        extraction_complete=True,
        semantic_order_reliable=True,
        citation_ready=True,
    )
    timestamp = datetime(2026, 7, 20, 18, 0, tzinfo=UTC)
    manifest = ProcessingManifest(
        pipeline_version="0.3.0",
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
        vector_visual_count=1,
        canonical_figure_count=1,
        canonical_table_count=1,
        semantic_mapping_count=1,
        order_diagnostic_count=1,
        paragraph_assembly_count=1,
        note_count=1,
        quality_assessment_count=2,
        qa_error_count=0,
        qa_warning_count=0,
        primary_corpus="corpus/semantic_page_bounded.txt",
        exact_corpus="corpus/native_exact_page_bounded.txt",
        semantic_corpus="corpus/semantic_page_bounded.txt",
        source_pdf="source/original.pdf",
        docling_coverage=coverage,
        quality=quality,
    )
    result = ProcessResult(
        ok=True,
        document_id="fixture",
        output_dir="C:/runtime/output/fixture",
        manifest="C:/runtime/output/fixture/manifest.json",
        primary_corpus="C:/runtime/output/fixture/corpus/semantic_page_bounded.txt",
        page_count=1,
        structurally_valid=True,
        extraction_complete=True,
        semantic_order_reliable=True,
        citation_ready=True,
    )
    issue = QAIssue(
        severity="warning",
        code="SYNTHETIC_ADVISORY",
        message="Synthetic scoped warning.",
        dimension="semantic",
        page_number=1,
        related_ids=[semantic.semantic_block_id],
        evidence={"confidence": 1.0},
    )
    qa_report = {
        "schema_version": "3.0",
        "ok": True,
        **quality.model_dump(mode="json"),
        "error_count": 0,
        "warning_count": 1,
        "issues": [issue.model_dump(mode="json")],
        "quality_assessments": [
            page_quality.model_dump(mode="json"),
            chunk_quality.model_dump(mode="json"),
        ],
    }
    processing_report = {
        "schema_version": "3.0",
        "document_id": "fixture",
        "profile": "strict-citation",
        "ocr": {
            "document_level_decision": False,
            "reason": "native text sufficient",
            "native_character_counts": [len(block.text)],
            "semantic_input_source": "native",
            "evidence_extraction_source": "native",
            "raster_risk_regions": 1,
            "ocr_regions_generated": 1,
        },
        "docling_coverage": coverage.model_dump(mode="json"),
        "semantic_order": {"pages": [{"page_number": 1}]},
        "counts": {
            "pages": 1,
            "blocks": 1,
            "semantic_blocks": 1,
            "chunks": 1,
            "visual_assets": 1,
            "vector_visuals": 1,
            "canonical_figures": 1,
            "canonical_tables": 1,
            "semantic_mappings": 1,
            "order_diagnostics": 1,
            "paragraph_assemblies": 1,
            "notes": 1,
            "references": 0,
            "footnotes": 1,
            "detected_pictures": 1,
            "classified_pictures": 1,
            "unresolved_picture_classifications": 0,
            "picture_classification_predictions": 1,
            "picture_classification_records": 1,
        },
        "picture_classification": {
            "configured": True,
            "docling_enabled": True,
            "requested": True,
            "enabled": True,
            "effective": True,
            "stage_status": "success",
            "classifier_model_id": "local/picture-classifier@fixture-revision",
            "picture_images_scale": 2.0,
            "generate_picture_images": False,
            "detected_pictures": 1,
            "classified_pictures": 1,
            "unresolved_picture_classifications": 0,
            "picture_classification_predictions": 1,
            "picture_classification_records": 1,
        },
        "visual_role_counts": {"figure": 1},
        "tools": [manifest.tools[0].model_dump(mode="json")],
        "quality": quality.model_dump(mode="json"),
        "qa": {"error_count": 0, "warning_count": 1},
        "quality_assessment_count": 2,
    }
    registry = ArtifactRegistry(
        artifacts=[
            ArtifactRecord(
                path="manifest.json",
                media_type="application/json",
                schema_ref="manifest.schema.json",
                record_count=None,
                sha256="f" * 64,
            )
        ]
    )
    return {
        "artifact-registry.schema.json": registry.model_dump(mode="json", by_alias=True),
        "canonical-figure.schema.json": _canonical_figure_fixture(),
        "canonical-table.schema.json": _canonical_table_fixture(),
        "chunk.schema.json": chunk.model_dump(mode="json"),
        "docling-coverage.schema.json": coverage.model_dump(mode="json"),
        "manifest.schema.json": manifest.model_dump(mode="json"),
        "note.schema.json": note.model_dump(mode="json"),
        "ocr-region.schema.json": ocr_region.model_dump(mode="json"),
        "order-diagnostic.schema.json": diagnostic.model_dump(mode="json"),
        "page.schema.json": page.model_dump(mode="json"),
        "paragraph-assembly.schema.json": assembly.model_dump(mode="json"),
        "picture-classification.schema.json": _picture_classification_fixture(),
        "process-result.schema.json": result.model_dump(mode="json"),
        "processing-report.schema.json": processing_report,
        "qa-report.schema.json": qa_report,
        "scoped-quality.schema.json": page_quality.model_dump(mode="json"),
        "semantic-block.schema.json": semantic.model_dump(mode="json"),
        "semantic-mapping.schema.json": mapping.model_dump(mode="json"),
        "text-block.schema.json": block.model_dump(mode="json"),
        "vector-visual.schema.json": vector.model_dump(mode="json"),
    }


def test_every_v3_schema_is_draft_2020_12_and_has_a_fixture() -> None:
    schemas = _schemas()
    fixtures = _fixtures()
    assert schemas.keys() == fixtures.keys()
    for name, schema in schemas.items():
        assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        assert schema["$id"].endswith(f"/schemas/v3/{name}")
        Draft202012Validator.check_schema(schema)


def test_all_v3_synthetic_artifacts_validate() -> None:
    schemas = _schemas()
    for schema_name, fixture in _fixtures().items():
        _validate(schema_name, fixture, schemas)


@pytest.mark.parametrize(  # type: ignore[untyped-decorator]
    ("schema_name", "mutation"),
    [
        ("manifest.schema.json", lambda value: value.__setitem__("schema_version", "2.0")),
        ("process-result.schema.json", lambda value: value.__setitem__("schema_version", "2.0")),
        ("docling-coverage.schema.json", lambda value: value.__setitem__("coverage_ratio", 1.1)),
        ("semantic-mapping.schema.json", lambda value: value.__setitem__("total_score", 1.1)),
        ("ocr-region.schema.json", lambda value: value.__setitem__("confidence", 101.0)),
        ("note.schema.json", lambda value: value.__setitem__("note_class", "invented")),
        ("vector-visual.schema.json", lambda value: value.__setitem__("page_number", 0)),
        (
            "artifact-registry.schema.json",
            lambda value: value["artifacts"][0].__setitem__("sha256", "bad"),
        ),
        ("paragraph-assembly.schema.json", lambda value: value.pop("segments")),
        (
            "picture-classification.schema.json",
            lambda value: value.__setitem__("picture_classifications", []),
        ),
        ("processing-report.schema.json", lambda value: value.pop("quality")),
    ],
)
def test_v3_contracts_reject_malformed_artifacts(
    schema_name: str,
    mutation: Any,
) -> None:
    schemas = _schemas()
    malformed = copy.deepcopy(_fixtures()[schema_name])
    mutation(malformed)
    with pytest.raises(ValidationError):
        _validate(schema_name, malformed, schemas)


def test_scoped_quality_requires_scope_identity() -> None:
    schemas = _schemas()
    page_quality = copy.deepcopy(_fixtures()["scoped-quality.schema.json"])
    page_quality["page_number"] = None
    with pytest.raises(ValidationError):
        _validate("scoped-quality.schema.json", page_quality, schemas)


def test_v3_process_and_qa_readiness_invariants() -> None:
    schemas = _schemas()
    result = copy.deepcopy(_fixtures()["process-result.schema.json"])
    result["ok"] = False
    with pytest.raises(ValidationError):
        _validate("process-result.schema.json", result, schemas)
    report = copy.deepcopy(_fixtures()["qa-report.schema.json"])
    report["ok"] = False
    with pytest.raises(ValidationError):
        _validate("qa-report.schema.json", report, schemas)


def test_picture_classification_schema_and_optional_figure_metadata() -> None:
    schemas = _schemas()
    classification = copy.deepcopy(_fixtures()["picture-classification.schema.json"])
    _validate("picture-classification.schema.json", classification, schemas)

    current_figure = _canonical_figure_fixture()
    old_figure = copy.deepcopy(current_figure)
    old_figure.pop("picture_classifications", None)
    old_figure.pop("picture_classification_ids", None)
    for asset in old_figure["assets"]:
        asset.pop("picture_classifications", None)
        asset.pop("picture_classification_ids", None)
    _validate("canonical-figure.schema.json", old_figure, schemas)

    classified_figure = copy.deepcopy(current_figure)
    prediction = copy.deepcopy(classification["picture_classifications"][0])
    classified_figure["picture_classifications"] = [prediction]
    classified_figure["picture_classification_ids"] = [classification["classification_id"]]
    classified_figure["assets"][0]["picture_classifications"] = [prediction]
    classified_figure["assets"][0]["picture_classification_ids"] = [
        classification["classification_id"]
    ]
    _validate("canonical-figure.schema.json", classified_figure, schemas)

    invalid_reverse_link = copy.deepcopy(classified_figure)
    invalid_reverse_link["picture_classification_ids"] = ["not-a-classification-id"]
    with pytest.raises(ValidationError):
        _validate("canonical-figure.schema.json", invalid_reverse_link, schemas)

    invalid_origin = copy.deepcopy(classification)
    invalid_origin["source_provenance"][0]["coordinate_origin"] = "BOTTOMLEFT"
    with pytest.raises(ValidationError):
        _validate("picture-classification.schema.json", invalid_origin, schemas)

    invalid_charspan = copy.deepcopy(classification)
    invalid_charspan["source_provenance"][0]["docling_charspan"] = [-1, 2]
    with pytest.raises(ValidationError):
        _validate("picture-classification.schema.json", invalid_charspan, schemas)

    with pytest.raises(ValueError, match="docling_charspan end"):
        PictureClassificationProvenanceRecord(
            page_number=1,
            coordinate_origin="TOPLEFT_PHYSICAL",
            docling_charspan=(5, 4),
        )


def test_picture_classification_manifest_and_report_fields_are_additive() -> None:
    schemas = _schemas()
    fixtures = _fixtures()

    current_manifest = copy.deepcopy(fixtures["manifest.schema.json"])
    assert current_manifest["picture_classifications"] == (
        "structured/picture_classifications.jsonl"
    )
    assert current_manifest["classified_picture_count"] == 0
    assert current_manifest["unresolved_picture_classification_count"] == 0
    _validate("manifest.schema.json", current_manifest, schemas)

    old_manifest = copy.deepcopy(current_manifest)
    for key in (
        "picture_classifications",
        "classified_picture_count",
        "unresolved_picture_classification_count",
    ):
        old_manifest.pop(key)
    _validate("manifest.schema.json", old_manifest, schemas)

    current_report = copy.deepcopy(fixtures["processing-report.schema.json"])
    _validate("processing-report.schema.json", current_report, schemas)
    old_report = copy.deepcopy(current_report)
    old_report.pop("picture_classification")
    for key in (
        "detected_pictures",
        "classified_pictures",
        "unresolved_picture_classifications",
        "picture_classification_predictions",
        "picture_classification_records",
    ):
        old_report["counts"].pop(key)
    _validate("processing-report.schema.json", old_report, schemas)

    missing_effective_model = copy.deepcopy(current_report)
    missing_effective_model["picture_classification"]["effective"] = True
    missing_effective_model["picture_classification"]["classifier_model_id"] = None
    with pytest.raises(ValidationError):
        _validate("processing-report.schema.json", missing_effective_model, schemas)

    old_coverage = copy.deepcopy(fixtures["docling-coverage.schema.json"])
    old_coverage.pop("enrichment_status", None)
    old_coverage.pop("enrichments_complete", None)
    _validate("docling-coverage.schema.json", old_coverage, schemas)


def test_export_preserves_v1_and_v2_byte_for_byte() -> None:
    retained_v1 = sorted(SCHEMA_ROOT.glob("*.schema.json"))
    retained_v2 = sorted(SCHEMA_ROOT.joinpath("v2").glob("*.schema.json"))
    assert retained_v1
    assert retained_v2
    retained = [*retained_v1, *retained_v2]
    before = {path: path.read_bytes() for path in retained}
    script = REPOSITORY_ROOT / "scripts" / "export_schemas.py"

    subprocess.run([sys.executable, str(script)], check=True)
    subprocess.run([sys.executable, str(script), "--check"], check=True)

    assert {path: path.read_bytes() for path in retained} == before
