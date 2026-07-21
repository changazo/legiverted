from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any

from legiverted.models import BoundingBox, PageRecord, SemanticBlockRecord


def _bbox(value: Any) -> BoundingBox | None:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or len(value) != 4:
        return None
    try:
        return BoundingBox(x0=value[0], y0=value[1], x1=value[2], y1=value[3])
    except (TypeError, ValueError):
        return None


def _intersection_ratio(block: BoundingBox, visual: BoundingBox) -> float:
    intersection_width = max(0.0, min(block.x1, visual.x1) - max(block.x0, visual.x0))
    intersection_height = max(0.0, min(block.y1, visual.y1) - max(block.y0, visual.y0))
    area = max(1.0, (block.x1 - block.x0) * (block.y1 - block.y0))
    return intersection_width * intersection_height / area


def _normalized_text(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value)).strip().casefold()


def _same_caption_text(left: str, right: str) -> bool:
    normalized_left = _normalized_text(left)
    normalized_right = _normalized_text(right)
    if not normalized_left or not normalized_right:
        return False
    if normalized_left == normalized_right:
        return True
    shorter, longer = sorted((normalized_left, normalized_right), key=len)
    return len(shorter) >= 24 and len(shorter) / len(longer) >= 0.75 and shorter in longer


def apply_canonical_visual_roles(
    pages: list[PageRecord],
    semantic_blocks: list[SemanticBlockRecord],
    canonical_figures: Sequence[Mapping[str, Any]],
    canonical_tables: Sequence[Mapping[str, Any]],
    *,
    include_figure_text_in_chunks: bool,
) -> dict[str, int]:
    """Keep dense visual labels out of prose chunks while retaining evidence."""

    figures_by_page: dict[int, list[tuple[str, BoundingBox]]] = {}
    for figure in canonical_figures:
        parsed = _bbox(figure.get("bbox"))
        if parsed is None:
            continue
        page_number = int(figure.get("page_number", 0))
        figure_id = str(figure.get("canonical_figure_id") or figure.get("figure_id") or "")
        if page_number > 0 and figure_id:
            figures_by_page.setdefault(page_number, []).append((figure_id, parsed))

    tables_by_page: dict[int, list[tuple[str, BoundingBox]]] = {}
    for table in canonical_tables:
        parsed = _bbox(table.get("bbox"))
        if parsed is None:
            continue
        page_number = int(table.get("page_number", 0))
        table_id = str(table.get("table_id") or table.get("canonical_table_id") or "")
        if page_number > 0 and table_id:
            tables_by_page.setdefault(page_number, []).append((table_id, parsed))

    canonical_caption_ids = {
        str(item.get("caption_id"))
        for item in [*canonical_figures, *canonical_tables]
        if item.get("caption_id")
    }
    canonical_caption_texts: dict[int, list[str]] = {}
    for item in [*canonical_figures, *canonical_tables]:
        caption = item.get("caption")
        if not isinstance(caption, str) or not caption.strip():
            continue
        try:
            page_number = int(item.get("page_number", 0))
        except (TypeError, ValueError):
            continue
        if page_number > 0:
            canonical_caption_texts.setdefault(page_number, []).append(caption)

    evidence_lookup = {block.block_id: block for page in pages for block in page.blocks}
    figure_text_count = 0
    table_text_count = 0
    for semantic in semantic_blocks:
        if semantic.role in {"header", "footer", "page_number", "stamp"}:
            continue
        semantic_ids = {semantic.semantic_block_id, *semantic.evidence_block_ids}
        is_canonical_caption = bool(semantic_ids & canonical_caption_ids) or any(
            _same_caption_text(semantic.text, caption)
            for caption in canonical_caption_texts.get(semantic.page_number, [])
        )
        if is_canonical_caption:
            continue
        bboxes = semantic.evidence_bboxes
        figure_ids = sorted(
            {
                figure_id
                for figure_id, visual_bbox in figures_by_page.get(semantic.page_number, [])
                if any(
                    _intersection_ratio(block_bbox, visual_bbox) >= 0.55 for block_bbox in bboxes
                )
            }
        )
        table_ids = sorted(
            {
                table_id
                for table_id, visual_bbox in tables_by_page.get(semantic.page_number, [])
                if any(
                    _intersection_ratio(block_bbox, visual_bbox) >= 0.55 for block_bbox in bboxes
                )
            }
        )
        if table_ids:
            semantic.canonical_table_ids = table_ids
            semantic.role = "table_text"
            semantic.excluded_from_chunks = True
            table_text_count += 1
        elif figure_ids and semantic.role != "raster_text":
            semantic.canonical_figure_ids = figure_ids
            semantic.role = "figure_text"
            semantic.excluded_from_chunks = not include_figure_text_in_chunks
            figure_text_count += 1
        for evidence_id in semantic.evidence_block_ids:
            evidence = evidence_lookup.get(evidence_id)
            if evidence is None:
                continue
            evidence.role = semantic.role
            evidence.excluded_from_semantic = semantic.excluded_from_chunks

    by_page: dict[int, list[SemanticBlockRecord]] = {}
    for semantic in semantic_blocks:
        by_page.setdefault(semantic.page_number, []).append(semantic)
    for page in pages:
        included = sorted(
            (
                block
                for block in by_page.get(page.page_number, [])
                if not block.excluded_from_chunks and block.text.strip()
            ),
            key=lambda block: block.semantic_order_index,
        )
        page.semantic_block_ids = [block.semantic_block_id for block in included]
        page.semantic_text = "\n\n".join(block.text for block in included)
    return {
        "figure_text_blocks": figure_text_count,
        "table_text_blocks": table_text_count,
    }
