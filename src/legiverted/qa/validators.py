from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from legiverted.models import (
    CanonicalFigureRecord,
    CanonicalTableRecord,
    ChunkRecord,
    DoclingCoverage,
    OCRRegionRecord,
    PageRecord,
    QAConfig,
    QAIssue,
    QualitySummary,
    SemanticBlockRecord,
)

_ABSOLUTE_PATH = re.compile(
    r"(?<![A-Za-z])(?:[A-Za-z]:(?:/{1,2}|\\{2})|/(?:Users|home)/)[^\"'\s]+"
)


def validate_outputs(
    *,
    expected_page_count: int,
    pages: list[PageRecord],
    chunks: list[ChunkRecord],
    primary_corpus: Path,
    config: QAConfig,
    semantic_blocks: list[SemanticBlockRecord] | None = None,
    docling_coverage: DoclingCoverage | None = None,
    ocr_regions: list[OCRRegionRecord] | None = None,
    canonical_figures: list[CanonicalFigureRecord] | None = None,
    canonical_tables: list[CanonicalTableRecord] | None = None,
    persisted_artifacts: list[Path] | None = None,
    record_absolute_paths: bool = False,
) -> list[QAIssue]:
    issues: list[QAIssue] = []

    if len(pages) != expected_page_count:
        issues.append(
            QAIssue(
                severity="error",
                code="PAGE_COUNT_MISMATCH",
                message=f"Expected {expected_page_count} pages but extracted {len(pages)}.",
            )
        )

    page_numbers = [page.page_number for page in pages]
    expected_numbers = list(range(1, expected_page_count + 1))
    if page_numbers != expected_numbers:
        issues.append(
            QAIssue(
                severity="error",
                code="NONCONTIGUOUS_PAGE_NUMBERS",
                message="Physical page numbers are not contiguous and one-based.",
                context={"page_numbers": page_numbers},
            )
        )

    for page in pages:
        if not page.normalized_text.strip() and config.warn_on_empty_page:
            issues.append(
                QAIssue(
                    severity="warning",
                    code="EMPTY_PAGE_TEXT",
                    message="No text was extracted from this page.",
                    page_number=page.page_number,
                )
            )
        replacement_count = page.raw_text.count("�")
        if replacement_count > config.replacement_character_threshold:
            issues.append(
                QAIssue(
                    severity="warning",
                    code="MANY_REPLACEMENT_CHARACTERS",
                    message=f"Page contains {replacement_count} Unicode replacement characters.",
                    page_number=page.page_number,
                )
            )
        for block in page.blocks:
            if not (
                0 <= block.bbox.x0 <= block.bbox.x1 <= page.width + 1
                and 0 <= block.bbox.y0 <= block.bbox.y1 <= page.height + 1
            ):
                issues.append(
                    QAIssue(
                        severity="warning",
                        code="BLOCK_OUTSIDE_PAGE",
                        message=f"Block {block.block_id} has coordinates outside the page bounds.",
                        page_number=page.page_number,
                        context={"bbox": block.bbox.as_list()},
                    )
                )

    valid_pages = set(page_numbers)
    for chunk in chunks:
        if chunk.page_number not in valid_pages:
            issues.append(
                QAIssue(
                    severity="error",
                    code="CHUNK_UNKNOWN_PAGE",
                    message=f"Chunk {chunk.chunk_id} references missing page {chunk.page_number}.",
                )
            )
        block_page_prefix = f"P{chunk.page_number:04d}-"
        foreign = [block for block in chunk.block_ids if not block.startswith(block_page_prefix)]
        if foreign:
            issues.append(
                QAIssue(
                    severity="error",
                    code="CHUNK_CROSSES_PAGE",
                    message=f"Chunk {chunk.chunk_id} references blocks from another page.",
                    page_number=chunk.page_number,
                    context={"foreign_block_ids": foreign},
                )
            )

    if not primary_corpus.exists():
        issues.append(
            QAIssue(
                severity="error",
                code="MISSING_PRIMARY_CORPUS",
                message="Primary page-bounded corpus was not written.",
            )
        )
    else:
        corpus_text = primary_corpus.read_text(encoding="utf-8")
        start_count = corpus_text.count("<<<PDF_PAGE_START")
        end_count = corpus_text.count("<<<PDF_PAGE_END")
        if start_count != expected_page_count or end_count != expected_page_count:
            issues.append(
                QAIssue(
                    severity="error",
                    code="PAGE_MARKER_COUNT_MISMATCH",
                    message=(
                        f"Corpus contains {start_count} start markers and {end_count} end markers "
                        f"for {expected_page_count} pages."
                    ),
                )
            )

    raw_text_counter = Counter(page.raw_text.strip() for page in pages if page.raw_text.strip())
    duplicates = [text for text, count in raw_text_counter.items() if count >= 3 and len(text) > 100]
    if duplicates:
        issues.append(
            QAIssue(
                severity="warning",
                code="REPEATED_PAGE_TEXT",
                message="At least three pages have identical long text; extraction may have duplicated content.",
                context={"duplicate_groups": len(duplicates)},
            )
        )

    semantic_blocks = semantic_blocks or []
    docling_coverage = docling_coverage or None
    ocr_regions = ocr_regions or []
    canonical_figures = canonical_figures or []
    canonical_tables = canonical_tables or []

    if docling_coverage is not None and not docling_coverage.complete:
        issues.append(
            QAIssue(
                severity="warning",
                code="DOCLING_PAGE_COVERAGE_MISMATCH",
                message="Docling did not represent every requested physical page.",
                related_ids=[f"P{page:04d}" for page in docling_coverage.missing_pages],
                evidence={
                    "requested_pages": docling_coverage.requested_pages,
                    "pages_seen": docling_coverage.pages_seen,
                    "missing_pages": docling_coverage.missing_pages,
                    "coverage_ratio": docling_coverage.coverage_ratio,
                },
                suggested_remediation="Use deterministic geometric fallback and inspect missing pages visually.",
            )
        )

    semantic_by_page: dict[int, list[SemanticBlockRecord]] = {}
    for semantic_item in semantic_blocks:
        semantic_by_page.setdefault(semantic_item.page_number, []).append(semantic_item)
    for page in pages:
        page_semantic = semantic_by_page.get(page.page_number, [])
        unresolved = [
            semantic_item
            for semantic_item in page_semantic
            if not semantic_item.evidence_block_ids and not semantic_item.ocr_region_ids
        ]
        confidence = page.semantic_order_confidence
        if unresolved or confidence is None or confidence < 0.65:
            issues.append(
                QAIssue(
                    severity="warning",
                    code="READING_ORDER_COLUMN_INTERLEAVING_RISK",
                    message="Semantic reading order is unresolved or below the reliable confidence threshold.",
                    page_number=page.page_number,
                    related_ids=[block.semantic_block_id for block in unresolved],
                    evidence={
                        "semantic_order_source": page.semantic_order_source,
                        "semantic_order_confidence": confidence,
                        "unresolved_semantic_mappings": len(unresolved),
                    },
                    suggested_remediation="Inspect the semantic-order overlay and reconcile unmatched evidence blocks.",
                )
            )

    for region in ocr_regions:
        if region.ocr_succeeded and not region.low_confidence:
            continue
        issues.append(
            QAIssue(
                severity="warning",
                code="RASTER_TEXT_RISK",
                message="A large raster region may contain text not reliably represented by native extraction.",
                page_number=region.page_number,
                related_ids=[region.region_id, *region.source_asset_ids],
                evidence={
                    "bbox": region.bbox.as_list(),
                    "image_area_ratio": region.image_area_ratio,
                    "overlapping_native_chars": region.overlapping_native_chars,
                    "ocr_attempted": region.ocr_attempted,
                    "ocr_succeeded": region.ocr_succeeded,
                    "ocr_confidence": region.confidence,
                },
                suggested_remediation="Inspect the region render and rerun local OCR with an appropriate language or PSM.",
            )
        )

    for figure in canonical_figures:
        if "duplicate_risk" in figure.warnings:
            issues.append(
                QAIssue(
                    severity="warning",
                    code="FIGURE_DUPLICATE_RISK",
                    message="Multiple visual assets could not be confidently collapsed into one scholarly figure.",
                    page_number=figure.page_number,
                    related_ids=[figure.figure_id, *figure.asset_ids],
                    evidence={"warnings": figure.warnings},
                    suggested_remediation="Review asset hashes, bounding boxes, panels, and shared caption.",
                )
            )
        if "caption_association_risk" in figure.warnings:
            issues.append(
                QAIssue(
                    severity="warning",
                    code="FIGURE_CAPTION_ASSOCIATION_RISK",
                    message="Figure-to-caption association is spatially or semantically ambiguous.",
                    page_number=figure.page_number,
                    related_ids=[figure.figure_id, *figure.asset_ids],
                    evidence={"caption": figure.caption, "warnings": figure.warnings},
                    suggested_remediation="Inspect the canonical figure crop and caption distance/orientation.",
                )
            )

    for table in canonical_tables:
        if table.cells and not any(
            warning in {"TABLE_STRUCTURE_MISSING", "OCR_DERIVED_UNSTRUCTURED_TABLE"}
            for warning in table.warnings
        ):
            continue
        issues.append(
            QAIssue(
                severity="warning",
                code="TABLE_STRUCTURE_MISSING",
                message="A canonical table has no resolved cell grid.",
                page_number=table.page_number,
                related_ids=[table.table_id],
                evidence={"caption": table.caption, "warnings": table.warnings},
                suggested_remediation="Inspect the table crop and enable or repair local table-structure extraction.",
            )
        )

    furniture_ids = {
        block.block_id
        for page in pages
        for block in page.blocks
        if block.excluded_from_semantic
    }
    for chunk in chunks:
        contamination = sorted(furniture_ids.intersection(chunk.block_ids))
        if contamination:
            issues.append(
                QAIssue(
                    severity="warning",
                    code="SEMANTIC_CHUNK_FURNITURE_CONTAMINATION",
                    message="A semantic chunk contains evidence classified as repeated page furniture.",
                    page_number=chunk.page_number,
                    related_ids=[chunk.chunk_id, *contamination],
                    evidence={"contaminating_block_ids": contamination},
                    suggested_remediation="Exclude header/footer/page-number/stamp roles and rebuild semantic chunks.",
                )
            )

    if not record_absolute_paths:
        for artifact in persisted_artifacts or []:
            if not artifact.exists() or not artifact.is_file():
                continue
            try:
                text = artifact.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            matches = sorted(set(_ABSOLUTE_PATH.findall(text)))
            if matches:
                issues.append(
                    QAIssue(
                        severity="warning",
                        code="ABSOLUTE_PATH_DISCLOSURE",
                        message="A persisted artifact discloses an absolute user or source path.",
                        evidence={"artifact": artifact.name, "matches": matches[:5]},
                        suggested_remediation="Persist basenames and processing-root-relative paths only.",
                    )
                )

    return issues


def derive_quality_summary(issues: list[QAIssue]) -> QualitySummary:
    structural_codes = {
        "PAGE_COUNT_MISMATCH",
        "NONCONTIGUOUS_PAGE_NUMBERS",
        "CHUNK_UNKNOWN_PAGE",
        "CHUNK_CROSSES_PAGE",
        "MISSING_PRIMARY_CORPUS",
        "PAGE_MARKER_COUNT_MISMATCH",
    }
    completeness_codes = {
        "DOCLING_PAGE_COVERAGE_MISMATCH",
        "EMPTY_PAGE_TEXT",
        "RASTER_TEXT_RISK",
        "TABLE_STRUCTURE_MISSING",
    }
    semantic_codes = {
        "READING_ORDER_COLUMN_INTERLEAVING_RISK",
        "SEMANTIC_CHUNK_FURNITURE_CONTAMINATION",
        "FIGURE_DUPLICATE_RISK",
        "FIGURE_CAPTION_ASSOCIATION_RISK",
    }
    codes = {issue.code for issue in issues}
    structurally_valid = not any(
        issue.severity == "error" or issue.code in structural_codes for issue in issues
    )
    extraction_complete = structurally_valid and not bool(codes & completeness_codes)
    semantic_order_reliable = structurally_valid and not bool(codes & semantic_codes)
    citation_ready = structurally_valid and extraction_complete and semantic_order_reliable
    return QualitySummary(
        structurally_valid=structurally_valid,
        extraction_complete=extraction_complete,
        semantic_order_reliable=semantic_order_reliable,
        citation_ready=citation_ready,
    )
