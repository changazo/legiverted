from __future__ import annotations

from pathlib import Path

import pytest

from legiverted.models import (
    BoundingBox,
    ChunkRecord,
    OCRRegionRecord,
    OrderDiagnosticRecord,
    PageRecord,
    QAConfig,
    QAIssue,
    SemanticBlockRecord,
    SemanticMappingRecord,
    TextBlock,
)
from legiverted.qa.validators import derive_scoped_quality_assessments, validate_outputs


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
