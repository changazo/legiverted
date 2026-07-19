from __future__ import annotations

import re

from legiverted.models import BoundingBox, ChunkRecord, PageRecord, TextBlock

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
        text=text,
        character_count=len(text),
        source_char_ranges=list(source_ranges),
    )


def build_page_safe_chunks(
    document_id: str, pages: list[PageRecord], max_chars: int
) -> list[ChunkRecord]:
    chunks: list[ChunkRecord] = []
    for page in pages:
        current_texts: list[str] = []
        current_blocks: list[str] = []
        current_ranges: list[dict[str, int | str]] = []
        chunk_index = 0

        source_blocks = [
            block
            for block in page.blocks
            if block.block_type == "text" and block.text.strip()
        ]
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

        for block in source_blocks:
            for start, end, piece in _split_text(block.text.strip(), max_chars):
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
                            source_ranges=current_ranges,
                        )
                    )
                    current_texts = []
                    current_blocks = []
                    current_ranges = []

                current_texts.append(piece)
                if block.block_id not in current_blocks:
                    current_blocks.append(block.block_id)
                current_ranges.append(
                    {
                        "block_id": block.block_id,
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
                            source_ranges=current_ranges,
                        )
                    )
                    current_texts = []
                    current_blocks = []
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
                    source_ranges=current_ranges,
                )
            )
    return chunks
