from __future__ import annotations

from pathlib import Path

from legiverted.models import (
    BoundingBox,
    CanonicalFigureRecord,
    CanonicalTableRecord,
    ChunkRecord,
    DoclingCoverage,
    OCRRegionRecord,
    PageRecord,
    QAConfig,
    SemanticBlockRecord,
    TextBlock,
)
from legiverted.qa.validators import derive_quality_summary, validate_outputs


def test_quality_qa_reports_semantic_extraction_and_privacy_risks(tmp_path: Path) -> None:
    bbox = BoundingBox(x0=10, y0=10, x1=200, y1=40)
    furniture = TextBlock(
        block_id="P0001-B0001",
        page_number=1,
        block_index=1,
        bbox=bbox,
        text="Repeated journal footer",
        role="footer",
        excluded_from_semantic=True,
    )
    page = PageRecord(
        page_index=0,
        page_number=1,
        width=600,
        height=800,
        raw_text=furniture.text,
        normalized_text=furniture.text,
        semantic_text=furniture.text,
        semantic_order_source="geometric_fallback",
        semantic_order_confidence=0.4,
        character_count=len(furniture.text),
        blocks=[furniture],
        excluded_furniture_block_ids=[furniture.block_id],
    )
    chunk = ChunkRecord(
        chunk_id="P0001-C0001",
        document_id="fixture",
        page_number=1,
        block_ids=[furniture.block_id],
        text=furniture.text,
        character_count=len(furniture.text),
    )
    semantic = SemanticBlockRecord(
        semantic_block_id="P0001-S0001",
        page_number=1,
        semantic_order_index=1,
        semantic_order_source="geometric_fallback",
        semantic_order_confidence=0.4,
        role="body",
        text="unmapped",
    )
    region = OCRRegionRecord(
        region_id="P0001-OCRR0001",
        page_number=1,
        bbox=BoundingBox(x0=20, y0=100, x1=580, y1=600),
        source="embedded_image",
        image_area_ratio=0.5,
        overlapping_native_chars=10,
        risk_score=0.9,
        screenshot_like=True,
        ocr_attempted=False,
    )
    corpus = tmp_path / "semantic.txt"
    corpus.write_text("<<<PDF_PAGE_START\n>>>\ntext\n<<<PDF_PAGE_END\n>>>", encoding="utf-8")
    leaked = tmp_path / "manifest.json"
    leaked.write_text('{"source":"C:\\\\Users\\\\person\\\\secret.pdf"}', encoding="utf-8")

    issues = validate_outputs(
        expected_page_count=1,
        pages=[page],
        chunks=[chunk],
        primary_corpus=corpus,
        config=QAConfig(),
        semantic_blocks=[semantic],
        docling_coverage=DoclingCoverage(
            requested_pages=[1],
            requested_range=[1, 1],
            pages_seen=[],
            missing_pages=[1],
        ),
        ocr_regions=[region],
        canonical_figures=[
            CanonicalFigureRecord(
                figure_id="FIG-0001",
                page_number=1,
                warnings=["duplicate_risk", "caption_association_risk"],
            )
        ],
        canonical_tables=[CanonicalTableRecord(table_id="TAB-0001", page_number=1)],
        persisted_artifacts=[leaked],
    )
    codes = {issue.code for issue in issues}
    assert {
        "READING_ORDER_COLUMN_INTERLEAVING_RISK",
        "DOCLING_PAGE_COVERAGE_MISMATCH",
        "RASTER_TEXT_RISK",
        "FIGURE_DUPLICATE_RISK",
        "FIGURE_CAPTION_ASSOCIATION_RISK",
        "TABLE_STRUCTURE_MISSING",
        "SEMANTIC_CHUNK_FURNITURE_CONTAMINATION",
        "ABSOLUTE_PATH_DISCLOSURE",
    } <= codes
    quality = derive_quality_summary(issues)
    assert quality.structurally_valid
    assert not quality.extraction_complete
    assert not quality.semantic_order_reliable
    assert not quality.citation_ready


def test_structured_table_without_caption_blocks_only_citation(tmp_path: Path) -> None:
    page = PageRecord(
        page_index=0,
        page_number=1,
        width=600,
        height=800,
        raw_text="Table body",
        normalized_text="Table body",
        semantic_text="Table body",
        semantic_order_source="native_single_column",
        semantic_order_confidence=0.95,
        character_count=10,
    )
    corpus = tmp_path / "semantic.txt"
    corpus.write_text(
        "<<<PDF_PAGE_START page=1>>>\nTable body\n<<<PDF_PAGE_END page=1>>>\n",
        encoding="utf-8",
    )
    table = CanonicalTableRecord(
        table_id="TAB-P0001-001",
        page_number=1,
        cells=[["header"], ["value"]],
        warnings=["TABLE_CAPTION_ASSOCIATION_RISK"],
    )

    issues = validate_outputs(
        expected_page_count=1,
        pages=[page],
        chunks=[],
        primary_corpus=corpus,
        config=QAConfig(require_complete_provenance=False),
        canonical_tables=[table],
    )

    assert [issue.code for issue in issues] == ["TABLE_CAPTION_ASSOCIATION_RISK"]
    quality = derive_quality_summary(issues)
    assert quality.structurally_valid is True
    assert quality.extraction_complete is True
    assert quality.semantic_order_reliable is True
    assert quality.citation_ready is False
