from __future__ import annotations

import re

from legiverted.models import (
    BoundingBox,
    ChunkRecord,
    PageRecord,
    SemanticBlockRecord,
    SemanticOrderSource,
    TextBlock,
)

_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\[(])")


def _split_text(text: str, max_chars: int) -> list[tuple[int, int, str]]:
    if len(text) <= max_chars:
        return [(0, len(text), text)]

    pieces: list[tuple[int, int, str]] = []
    start = 0
    while start < len(text):
        hard_end = min(start + max_chars, len(text))
        if hard_end == len(text):
            end = hard_end
        else:
            window = text[start:hard_end]
            matches = list(_SENTENCE_BOUNDARY.finditer(window))
            if matches and matches[-1].start() >= max_chars // 2:
                end = start + matches[-1].start()
            else:
                whitespace = window.rfind(" ")
                end = start + whitespace if whitespace >= max_chars // 2 else hard_end
        piece = text[start:end].strip()
        if piece:
            leading = len(text[start:end]) - len(text[start:end].lstrip())
            trailing_end = end - (len(text[start:end]) - len(text[start:end].rstrip()))
            pieces.append((start + leading, trailing_end, piece))
        start = max(end, start + 1)
        while start < len(text) and text[start].isspace():
            start += 1
    return pieces


def _build_chunk(
    *,
    document_id: str,
    page: PageRecord,
    chunk_index: int,
    texts: list[str],
    block_ids: list[str],
    semantic_block_ids: list[str],
    block_bboxes: dict[str, list[float]],
    omitted_block_ids: list[str],
    ocr_region_ids: list[str],
    semantic_order_sources: list[SemanticOrderSource],
    semantic_confidences: list[float],
    paragraph_ids: list[str],
    source_ranges: list[dict[str, int | str]],
) -> ChunkRecord:
    text = "\n\n".join(texts).strip()
    return ChunkRecord(
        chunk_id=f"P{page.page_number:04d}-C{chunk_index:04d}",
        document_id=document_id,
        page_number=page.page_number,
        pdf_page_label=page.pdf_page_label,
        printed_page_label=page.printed_page_label.value if page.printed_page_label else None,
        block_ids=list(block_ids),
        semantic_block_ids=list(semantic_block_ids),
        block_bboxes=dict(block_bboxes),
        omitted_block_ids=list(omitted_block_ids),
        ocr_region_ids=list(ocr_region_ids),
        semantic_order_sources=list(dict.fromkeys(semantic_order_sources)),
        semantic_order_confidence=(min(semantic_confidences) if semantic_confidences else None),
        paragraph_ids=list(dict.fromkeys(paragraph_ids)),
        text=text,
        character_count=len(text),
        source_char_ranges=list(source_ranges),
    )


def build_page_safe_chunks(
    document_id: str,
    pages: list[PageRecord],
    max_chars: int,
    semantic_blocks: list[SemanticBlockRecord] | None = None,
) -> list[ChunkRecord]:
    chunks: list[ChunkRecord] = []
    semantic_by_page: dict[int, list[SemanticBlockRecord]] = {}
    for block in semantic_blocks or []:
        semantic_by_page.setdefault(block.page_number, []).append(block)
    for page in pages:
        current_texts: list[str] = []
        current_blocks: list[str] = []
        current_semantic_blocks: list[str] = []
        current_bboxes: dict[str, list[float]] = {}
        current_ocr_regions: list[str] = []
        current_sources: list[SemanticOrderSource] = []
        current_confidences: list[float] = []
        current_paragraph_ids: list[str] = []
        current_ranges: list[dict[str, int | str]] = []
        chunk_index = 0

        semantic_page_blocks = [
            block
            for block in sorted(
                semantic_by_page.get(page.page_number, []),
                key=lambda item: item.semantic_order_index,
            )
            if not block.excluded_from_chunks and block.text.strip()
        ]
        source_blocks: list[TextBlock | SemanticBlockRecord] = []
        if semantic_page_blocks:
            source_blocks.extend(semantic_page_blocks)
        else:
            source_blocks.extend(
                native_block
                for native_block in page.blocks
                if native_block.block_type == "text"
                and native_block.text.strip()
                and not native_block.excluded_from_semantic
            )
        if not source_blocks and page.normalized_text:
            source_blocks = [
                TextBlock(
                    block_id=f"P{page.page_number:04d}-B0000",
                    page_number=page.page_number,
                    block_index=0,
                    bbox=BoundingBox(x0=0, y0=0, x1=page.width, y1=page.height),
                    text=page.normalized_text,
                )
            ]

        for source_block in source_blocks:
            for start, end, piece in _split_text(source_block.text.strip(), max_chars):
                projected = len("\n\n".join([*current_texts, piece]))
                if current_texts and projected > max_chars:
                    chunk_index += 1
                    chunks.append(
                        _build_chunk(
                            document_id=document_id,
                            page=page,
                            chunk_index=chunk_index,
                            texts=current_texts,
                            block_ids=current_blocks,
                            semantic_block_ids=current_semantic_blocks,
                            block_bboxes=current_bboxes,
                            omitted_block_ids=page.excluded_furniture_block_ids,
                            ocr_region_ids=current_ocr_regions,
                            semantic_order_sources=current_sources,
                            semantic_confidences=current_confidences,
                            paragraph_ids=current_paragraph_ids,
                            source_ranges=current_ranges,
                        )
                    )
                    current_texts = []
                    current_blocks = []
                    current_semantic_blocks = []
                    current_bboxes = {}
                    current_ocr_regions = []
                    current_sources = []
                    current_confidences = []
                    current_paragraph_ids = []
                    current_ranges = []

                current_texts.append(piece)
                evidence_ids = (
                    source_block.evidence_block_ids
                    if isinstance(source_block, SemanticBlockRecord)
                    else [source_block.block_id]
                )
                semantic_id = (
                    source_block.semantic_block_id
                    if isinstance(source_block, SemanticBlockRecord)
                    else source_block.block_id
                )
                for evidence_id in evidence_ids:
                    if evidence_id not in current_blocks:
                        current_blocks.append(evidence_id)
                if semantic_id not in current_semantic_blocks:
                    current_semantic_blocks.append(semantic_id)
                if isinstance(source_block, SemanticBlockRecord):
                    for evidence_id, bbox in zip(
                        source_block.evidence_block_ids,
                        source_block.evidence_bboxes,
                        strict=False,
                    ):
                        current_bboxes[evidence_id] = bbox.as_list()
                    current_ocr_regions.extend(
                        region
                        for region in source_block.ocr_region_ids
                        if region not in current_ocr_regions
                    )
                    current_sources.append(source_block.semantic_order_source)
                    current_confidences.append(source_block.semantic_order_confidence)
                    if source_block.paragraph_id:
                        current_paragraph_ids.append(source_block.paragraph_id)
                else:
                    current_bboxes[source_block.block_id] = source_block.bbox.as_list()
                    if source_block.semantic_order_source:
                        current_sources.append(source_block.semantic_order_source)
                    if source_block.semantic_order_confidence is not None:
                        current_confidences.append(source_block.semantic_order_confidence)
                current_ranges.append(
                    {
                        "block_id": semantic_id,
                        "char_start": start,
                        "char_end": end,
                    }
                )
                if len(piece) >= max_chars:
                    chunk_index += 1
                    chunks.append(
                        _build_chunk(
                            document_id=document_id,
                            page=page,
                            chunk_index=chunk_index,
                            texts=current_texts,
                            block_ids=current_blocks,
                            semantic_block_ids=current_semantic_blocks,
                            block_bboxes=current_bboxes,
                            omitted_block_ids=page.excluded_furniture_block_ids,
                            ocr_region_ids=current_ocr_regions,
                            semantic_order_sources=current_sources,
                            semantic_confidences=current_confidences,
                            paragraph_ids=current_paragraph_ids,
                            source_ranges=current_ranges,
                        )
                    )
                    current_texts = []
                    current_blocks = []
                    current_semantic_blocks = []
                    current_bboxes = {}
                    current_ocr_regions = []
                    current_sources = []
                    current_confidences = []
                    current_paragraph_ids = []
                    current_ranges = []

        if current_texts:
            chunk_index += 1
            chunks.append(
                _build_chunk(
                    document_id=document_id,
                    page=page,
                    chunk_index=chunk_index,
                    texts=current_texts,
                    block_ids=current_blocks,
                    semantic_block_ids=current_semantic_blocks,
                    block_bboxes=current_bboxes,
                    omitted_block_ids=page.excluded_furniture_block_ids,
                    ocr_region_ids=current_ocr_regions,
                    semantic_order_sources=current_sources,
                    semantic_confidences=current_confidences,
                    paragraph_ids=current_paragraph_ids,
                    source_ranges=current_ranges,
                )
            )
    return chunks
