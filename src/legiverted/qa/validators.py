from __future__ import annotations

from collections import Counter
from pathlib import Path

from legiverted.models import ChunkRecord, PageRecord, QAConfig, QAIssue


def validate_outputs(
    *,
    expected_page_count: int,
    pages: list[PageRecord],
    chunks: list[ChunkRecord],
    primary_corpus: Path,
    config: QAConfig,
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

    return issues
