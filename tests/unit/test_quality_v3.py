from __future__ import annotations

from pathlib import Path

import pytest

from legiverted.models import (
    BoundingBox,
    ChunkRecord,
    DoclingCoverage,
    OCRRegionRecord,
    OrderDiagnosticRecord,
    PageRecord,
    PictureClassificationPredictionRecord,
    PictureClassificationProvenanceRecord,
    PictureClassificationRecord,
    QAConfig,
    QAIssue,
    SemanticBlockRecord,
    SemanticMappingRecord,
    TextBlock,
)
from legiverted.qa.validators import derive_scoped_quality_assessments, validate_outputs
from legiverted.reconcile.picture_classifications import build_picture_classification_layer


def _page(page_number: int) -> PageRecord:
    block = TextBlock(
        block_id=f"P{page_number:04d}-B0001",
        page_number=page_number,
        block_index=1,
        bbox=BoundingBox(x0=72, y0=100, x1=528, y1=160),
        text=f"Native text page {page_number}",
    )
    return PageRecord(
        page_index=page_number - 1,
        page_number=page_number,
        width=600,
        height=800,
        raw_text=block.text,
        normalized_text=block.text,
        character_count=len(block.text),
        semantic_order_source="docling",
        semantic_order_confidence=0.95,
        blocks=[block],
    )


def _chunk(page_number: int) -> ChunkRecord:
    text = f"Chunk page {page_number}"
    return ChunkRecord(
        chunk_id=f"P{page_number:04d}-C0001",
        document_id="DOC-QUALITY",
        page_number=page_number,
        block_ids=[f"P{page_number:04d}-B0001"],
        semantic_block_ids=[f"P{page_number:04d}-S0001"],
        text=text,
        character_count=len(text),
    )


def test_document_can_be_degraded_while_pages_and_chunks_remain_clean() -> None:
    pages = [_page(1), _page(2)]
    chunks = [_chunk(1), _chunk(2)]
    issue = QAIssue(
        severity="warning",
        code="ABSOLUTE_PATH_DISCLOSURE",
        message="Synthetic document-level privacy issue.",
    )

    document, assessments = derive_scoped_quality_assessments([issue], pages, chunks)

    assert document.citation_ready is False
    assert document.structurally_valid is True
    page_and_chunk = [item for item in assessments if item.scope != "document"]
    assert page_and_chunk
    assert all(item.citation_ready for item in page_and_chunk)
    assert all(item.issue_ids == [] for item in page_and_chunk)


@pytest.mark.parametrize("severity", ["warning", "error"])
def test_quality_dimension_impacts_do_not_depend_on_severity(severity: str) -> None:
    pages = [_page(1), _page(2)]
    chunks = [_chunk(1), _chunk(2)]
    issues = [
        QAIssue(
            severity=severity,  # type: ignore[arg-type]
            code="READING_ORDER_COLUMN_INTERLEAVING_RISK",
            message="Synthetic semantic issue.",
            page_number=1,
        ),
        QAIssue(
            severity=severity,  # type: ignore[arg-type]
            code="RASTER_TEXT_RISK",
            message="Synthetic completeness issue.",
            page_number=2,
        ),
    ]

    document, _assessments = derive_scoped_quality_assessments(issues, pages, chunks)

    assert document.structurally_valid is True
    assert document.extraction_complete is False
    assert document.semantic_order_reliable is False
    assert pages[0].quality is not None
    assert pages[0].quality.extraction_complete is True
    assert pages[0].quality.semantic_order_reliable is False
    assert pages[1].quality is not None
    assert pages[1].quality.extraction_complete is False
    assert pages[1].quality.semantic_order_reliable is True
    assert chunks[0].quality is not None
    assert chunks[0].quality.semantic_order_reliable is False
    assert chunks[0].quality.extraction_complete is True
    assert chunks[1].quality is not None
    assert chunks[1].quality.extraction_complete is False
    assert chunks[1].quality.semantic_order_reliable is True


def test_unresolved_enrichment_mapping_does_not_imply_order_failure(
    tmp_path: Path,
) -> None:
    pages = [_page(1), _page(2)]
    correct_second_bbox = pages[1].blocks[0].bbox
    semantic_blocks = [
        SemanticBlockRecord(
            semantic_block_id="P0001-S0001",
            page_number=1,
            semantic_order_index=0,
            semantic_order_source="docling",
            semantic_order_confidence=0.9,
            role="body",
            text="Invalid provenance block",
            evidence_block_ids=["P0001-MISSING", "P0002-B0001"],
            evidence_bboxes=[BoundingBox(x0=1, y0=1, x1=2, y1=2)],
            ocr_region_ids=["P0001-OCR-MISSING"],
        ),
        SemanticBlockRecord(
            semantic_block_id="P0002-S0001",
            page_number=2,
            semantic_order_index=0,
            semantic_order_source="docling",
            semantic_order_confidence=0.9,
            role="body",
            text="Valid page two block",
            evidence_block_ids=["P0002-B0001"],
            evidence_bboxes=[correct_second_bbox],
        ),
    ]
    bad_chunk = ChunkRecord(
        chunk_id="P0001-C0001",
        document_id="DOC-PROVENANCE",
        page_number=1,
        block_ids=["P0001-MISSING"],
        semantic_block_ids=["P0001-S-MISSING", "P0002-S0001"],
        block_bboxes={"P0001-B0001": [0, 0, 1, 1]},
        text="Broken chunk provenance",
        character_count=23,
        source_char_ranges=[{"block_id": "P0001-S-MISSING", "char_start": -1, "char_end": 2}],
    )
    mapping = SemanticMappingRecord(
        mapping_id="MAP-P0001-UNRESOLVED",
        page_number=1,
        relation="unresolved_native",
        status="unresolved",
        confidence=0.2,
        reason="synthetic_text_and_bbox_disagreement",
    )
    corpus = tmp_path / "corpus.txt"
    corpus.write_text(
        "<<<PDF_PAGE_START page=1>>>\n<<<PDF_PAGE_END page=1>>>\n"
        "<<<PDF_PAGE_START page=2>>>\n<<<PDF_PAGE_END page=2>>>\n",
        encoding="utf-8",
    )

    issues = validate_outputs(
        expected_page_count=2,
        pages=pages,
        chunks=[bad_chunk],
        primary_corpus=corpus,
        config=QAConfig(warn_on_empty_page=False),
        semantic_blocks=semantic_blocks,
        semantic_mappings=[mapping],
    )

    by_code = {issue.code: issue for issue in issues}
    assert "READING_ORDER_COLUMN_INTERLEAVING_RISK" not in by_code
    semantic_issue = by_code["SEMANTIC_PROVENANCE_INVALID"]
    assert semantic_issue.page_number == 1
    assert semantic_issue.evidence["missing_evidence_block_ids"] == ["P0001-MISSING"]
    assert semantic_issue.evidence["foreign_evidence_block_ids"] == ["P0002-B0001"]
    assert semantic_issue.evidence["missing_ocr_region_ids"] == ["P0001-OCR-MISSING"]
    assert semantic_issue.evidence["bbox_mismatch"] is True
    chunk_issue = by_code["CHUNK_PROVENANCE_INVALID"]
    assert chunk_issue.scope == "chunk"
    assert chunk_issue.chunk_id == bad_chunk.chunk_id
    assert chunk_issue.evidence["missing_semantic_block_ids"] == ["P0001-S-MISSING"]
    assert chunk_issue.evidence["foreign_semantic_block_ids"] == ["P0002-S0001"]
    assert chunk_issue.evidence["missing_evidence_block_ids"] == ["P0001-MISSING"]
    assert chunk_issue.evidence["bbox_mismatch_block_ids"] == ["P0001-B0001"]
    assert chunk_issue.evidence["invalid_source_ranges"] == 1


def test_concrete_order_diagnostic_blocks_citation_readiness(tmp_path: Path) -> None:
    page = _page(1)
    chunk = _chunk(1)
    corpus = tmp_path / "corpus.txt"
    corpus.write_text(
        "<<<PDF_PAGE_START page=1>>>\ntext\n<<<PDF_PAGE_END page=1>>>\n",
        encoding="utf-8",
    )
    mapping = SemanticMappingRecord(
        mapping_id="P0001-MAP0001",
        page_number=1,
        relation="unresolved_native",
        status="unresolved",
        evidence_block_ids=["P0001-B0001"],
        reason="ambiguous_column_membership",
    )
    diagnostic = OrderDiagnosticRecord(
        diagnostic_id="OD-000001",
        page_number=1,
        code="SUSPICIOUS_COLUMN_TRANSITION",
        related_mapping_ids=[mapping.mapping_id],
        confidence=0.4,
        reason="Synthetic right-to-left re-entry in a body region.",
    )

    issues = validate_outputs(
        expected_page_count=1,
        pages=[page],
        chunks=[chunk],
        primary_corpus=corpus,
        config=QAConfig(warn_on_empty_page=False, require_complete_provenance=False),
        semantic_mappings=[mapping],
        order_diagnostics=[diagnostic],
    )

    issue = next(item for item in issues if item.code == "READING_ORDER_COLUMN_INTERLEAVING_RISK")
    assert issue.related_ids == [diagnostic.diagnostic_id, mapping.mapping_id]
    assert issue.evidence["unresolved_semantic_mappings"] == 1
    assert issue.evidence["unresolved_mappings_are_context_only"] is True
    quality, _assessments = derive_scoped_quality_assessments(issues, [page], [chunk])
    assert quality.semantic_order_reliable is False
    assert quality.citation_ready is False


def test_raster_region_resolved_by_native_text_is_not_a_residual_risk(
    tmp_path: Path,
) -> None:
    page = _page(1)
    corpus = tmp_path / "corpus.txt"
    corpus.write_text(
        "<<<PDF_PAGE_START page=1>>>\ntext\n<<<PDF_PAGE_END page=1>>>\n",
        encoding="utf-8",
    )
    region = OCRRegionRecord(
        region_id="P0001-OCRR0001",
        page_number=1,
        bbox=BoundingBox(x0=72, y0=100, x1=528, y1=300),
        source="embedded_image",
        image_area_ratio=0.2,
        overlapping_native_chars=200,
        risk_score=0.7,
        screenshot_like=True,
        ocr_attempted=True,
        ocr_succeeded=False,
        low_confidence=True,
        parameters={
            "outcome": "resolved_by_native_text",
            "residual_risk": False,
            "usable_for_semantics": False,
        },
    )

    issues = validate_outputs(
        expected_page_count=1,
        pages=[page],
        chunks=[],
        primary_corpus=corpus,
        config=QAConfig(warn_on_empty_page=False, require_complete_provenance=False),
        ocr_regions=[region],
    )

    assert all(issue.code != "RASTER_TEXT_RISK" for issue in issues)


@pytest.mark.parametrize(
    ("stage_status", "expected_code"),
    [
        ("unavailable", "PICTURE_CLASSIFICATION_UNAVAILABLE"),
        ("failed", "PICTURE_CLASSIFICATION_FAILED"),
    ],
)
def test_picture_classification_stage_failures_have_document_completeness_scope(
    tmp_path: Path,
    stage_status: str,
    expected_code: str,
) -> None:
    page = _page(1)
    chunk = _chunk(1)
    corpus = tmp_path / f"{stage_status}.txt"
    corpus.write_text(
        "<<<PDF_PAGE_START page=1>>>\ntext\n<<<PDF_PAGE_END page=1>>>\n",
        encoding="utf-8",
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
        enrichments_complete=False,
        enrichment_status={
            "complete": False,
            "stages": {
                "picture_classification": {
                    "requested": True,
                    "status": stage_status,
                    "detected_count": 1,
                    "completed_count": 0,
                    "unresolved_count": 1,
                    "unresolved_source_element_ids": ["#/pictures/0"],
                }
            },
        },
    )

    issues = validate_outputs(
        expected_page_count=1,
        pages=[page],
        chunks=[chunk],
        primary_corpus=corpus,
        config=QAConfig(warn_on_empty_page=False, require_complete_provenance=False),
        docling_coverage=coverage,
    )
    quality, assessments = derive_scoped_quality_assessments(issues, [page], [chunk])
    issue = next(item for item in issues if item.code == expected_code)

    assert issue.dimension == "completeness"
    assert issue.scope == "document"
    assert issue.related_ids == ["#/pictures/0"]
    assert quality.structurally_valid is True
    assert quality.extraction_complete is False
    assert quality.semantic_order_reliable is True
    assert quality.citation_ready is False
    assert all(
        assessment.citation_ready
        for assessment in assessments
        if assessment.scope in {"page", "chunk"}
    )


def test_picture_classification_grounding_and_score_risks_are_page_scoped() -> None:
    page = _page(1)
    chunk = _chunk(1)
    layer = build_picture_classification_layer(
        {
            "pictures": [
                {
                    "self_ref": "#/pictures/0",
                    "prov": [
                        {
                            "page_no": 1,
                            "bbox": {
                                "l": 72,
                                "t": 600,
                                "r": 300,
                                "b": 400,
                                "coord_origin": "BOTTOMLEFT",
                            },
                        }
                    ],
                    "meta": {
                        "classification": {
                            "created_by": "local-fixture-classifier",
                            "predictions": [
                                {"class_name": "diagram", "confidence": 0.45},
                                {"class_name": "logo", "confidence": 0.43},
                            ],
                        }
                    },
                }
            ]
        },
        pages=[page],
        raw_visual_assets=[],
        canonical_figures=[],
        minimum_confidence=0.8,
        conflict_margin=0.05,
    )

    issues = list(layer.issues)
    quality, _assessments = derive_scoped_quality_assessments(issues, [page], [chunk])
    by_code = {issue.code: issue for issue in issues}

    assert set(by_code) == {
        "PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED",
        "PICTURE_CLASSIFICATION_LOW_CONFIDENCE",
        "PICTURE_CLASSIFICATION_CONFLICT",
    }
    assert by_code["PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED"].dimension == "citation"
    assert by_code["PICTURE_CLASSIFICATION_LOW_CONFIDENCE"].dimension == "citation"
    assert by_code["PICTURE_CLASSIFICATION_CONFLICT"].dimension == "citation"
    assert all(issue.scope == "page" and issue.page_number == 1 for issue in issues)
    assert layer.records[0].provenance_resolved is False
    assert set(layer.records[0].warnings) == set(by_code)
    assert quality.structurally_valid is True
    assert quality.extraction_complete is True
    assert quality.semantic_order_reliable is True
    assert quality.citation_ready is False
    assert page.quality is not None
    assert page.quality.semantic_order_reliable is True
    assert page.quality.citation_ready is False
    assert chunk.quality is not None
    assert chunk.quality.citation_ready is True


def test_validator_derives_scoped_issues_from_classification_records(
    tmp_path: Path,
) -> None:
    page = _page(1)
    chunk = _chunk(1)
    corpus = tmp_path / "classification-record.txt"
    corpus.write_text(
        "<<<PDF_PAGE_START page=1>>>\ntext\n<<<PDF_PAGE_END page=1>>>\n",
        encoding="utf-8",
    )
    record = PictureClassificationRecord(
        classification_id="PICCLS-P0001-0001",
        page_number=1,
        source_element_id="#/pictures/0",
        source_provenance=[
            PictureClassificationProvenanceRecord(
                page_number=1,
                coordinate_origin="TOPLEFT_PHYSICAL",
            )
        ],
        picture_classifications=[
            PictureClassificationPredictionRecord(
                classification_label="diagram",
                confidence=0.49,
                classifier_id="local-fixture-classifier",
            ),
            PictureClassificationPredictionRecord(
                classification_label="logo",
                confidence=0.45,
                classifier_id="local-fixture-classifier",
            ),
        ],
        provenance_resolved=False,
        unresolved_reason="raw_visual_asset_not_found",
    )

    issues = validate_outputs(
        expected_page_count=1,
        pages=[page],
        chunks=[chunk],
        primary_corpus=corpus,
        config=QAConfig(warn_on_empty_page=False, require_complete_provenance=False),
        picture_classifications=[record],
    )
    by_code = {issue.code: issue for issue in issues}

    assert {
        "PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED",
        "PICTURE_CLASSIFICATION_LOW_CONFIDENCE",
        "PICTURE_CLASSIFICATION_CONFLICT",
    } <= set(by_code)
    assert by_code["PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED"].dimension == "citation"
    assert by_code["PICTURE_CLASSIFICATION_LOW_CONFIDENCE"].dimension == "citation"
    assert by_code["PICTURE_CLASSIFICATION_CONFLICT"].dimension == "citation"
    assert all(
        by_code[code].page_number == 1
        for code in (
            "PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED",
            "PICTURE_CLASSIFICATION_LOW_CONFIDENCE",
            "PICTURE_CLASSIFICATION_CONFLICT",
        )
    )


def test_missing_classification_registry_artifact_is_document_structural(
    tmp_path: Path,
) -> None:
    page = _page(1)
    chunk = _chunk(1)
    corpus = tmp_path / "registry.txt"
    corpus.write_text(
        "<<<PDF_PAGE_START page=1>>>\ntext\n<<<PDF_PAGE_END page=1>>>\n",
        encoding="utf-8",
    )
    expected_path = "structured/picture_classifications.jsonl"

    issues = validate_outputs(
        expected_page_count=1,
        pages=[page],
        chunks=[chunk],
        primary_corpus=corpus,
        config=QAConfig(warn_on_empty_page=False, require_complete_provenance=False),
        expected_enrichment_artifacts={expected_path},
        registered_artifact_paths=set(),
    )
    quality, assessments = derive_scoped_quality_assessments(issues, [page], [chunk])
    issue = next(
        item for item in issues if item.code == "ENRICHMENT_ARTIFACT_MISSING_FROM_REGISTRY"
    )

    assert issue.severity == "error"
    assert issue.dimension == "structural"
    assert issue.scope == "document"
    assert issue.related_ids == [expected_path]
    assert quality.structurally_valid is False
    assert quality.citation_ready is False
    assert all(not assessment.structurally_valid for assessment in assessments)
