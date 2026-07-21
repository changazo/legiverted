from __future__ import annotations

from collections.abc import Mapping, Sequence
from itertools import pairwise
from pathlib import Path
from typing import Any

import pymupdf

from legiverted.models import (
    OCRRegionRecord,
    OrderDiagnosticRecord,
    PageRecord,
    SemanticBlockRecord,
)


def render_overlays(
    source_pdf: Path,
    pages: list[PageRecord],
    output_dir: Path,
    dpi: int = 150,
    ocr_regions: list[OCRRegionRecord] | None = None,
    semantic_blocks: list[SemanticBlockRecord] | None = None,
    order_diagnostics: list[OrderDiagnosticRecord] | None = None,
    vector_visuals: Sequence[Mapping[str, Any]] | None = None,
    canonical_figures: Sequence[Mapping[str, Any]] | None = None,
    canonical_tables: Sequence[Mapping[str, Any]] | None = None,
    picture_classifications: Sequence[Mapping[str, Any]] | None = None,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    with pymupdf.open(source_pdf) as document:
        for page_record in pages:
            page = document[page_record.page_number - 1]
            shape = page.new_shape()
            ordered_centers: list[tuple[int, tuple[float, float]]] = []
            for block in page_record.blocks:
                rect = pymupdf.Rect(*block.bbox.as_list())
                shape.draw_rect(rect)
                semantic_label = (
                    f" S{block.semantic_order_index:03d}"
                    if block.semantic_order_index is not None
                    else " S?"
                )
                role_label = f" {block.role}" if block.role != "unknown" else ""
                shape.insert_text(
                    (rect.x0, max(6, rect.y0 - 2)),
                    f"{block.block_id}{semantic_label}{role_label}",
                    fontsize=5,
                )
                if block.semantic_order_index is not None and not block.excluded_from_semantic:
                    ordered_centers.append(
                        (
                            block.semantic_order_index,
                            ((rect.x0 + rect.x1) / 2.0, (rect.y0 + rect.y1) / 2.0),
                        )
                    )
            ordered_centers.sort(key=lambda item: item[0])
            for (_start_index, start), (_end_index, end) in pairwise(ordered_centers):
                shape.draw_line(start, end)
            for region in ocr_regions or []:
                if region.page_number != page_record.page_number:
                    continue
                rect = pymupdf.Rect(*region.bbox.as_list())
                shape.draw_rect(rect)
                shape.insert_text(
                    (rect.x0, min(page.rect.height - 6, rect.y1 + 7)),
                    f"{region.region_id} raster-risk={region.risk_score:.2f}",
                    fontsize=6,
                    color=(1, 0, 0),
                )
            semantic_lookup = {
                block.semantic_block_id: block
                for block in semantic_blocks or []
                if block.page_number == page_record.page_number
            }
            for diagnostic in order_diagnostics or []:
                if diagnostic.page_number != page_record.page_number:
                    continue
                left = semantic_lookup.get(diagnostic.from_semantic_block_id or "")
                right = semantic_lookup.get(diagnostic.to_semantic_block_id or "")
                if left and right and left.evidence_bboxes and right.evidence_bboxes:
                    left_bbox, right_bbox = left.evidence_bboxes[0], right.evidence_bboxes[0]
                    start = ((left_bbox.x0 + left_bbox.x1) / 2, (left_bbox.y0 + left_bbox.y1) / 2)
                    end = ((right_bbox.x0 + right_bbox.x1) / 2, (right_bbox.y0 + right_bbox.y1) / 2)
                    shape.draw_line(start, end)
                shape.insert_text(
                    (6, 10 + 7 * page_record.order_diagnostic_ids.index(diagnostic.diagnostic_id)),
                    f"{diagnostic.diagnostic_id} {diagnostic.code}",
                    fontsize=5,
                    color=(1, 0, 0),
                )
            visual_groups = (
                (vector_visuals or [], "VECTOR"),
                (canonical_figures or [], "FIGURE"),
                (canonical_tables or [], "TABLE"),
                (picture_classifications or [], "PICTURE-CLASS"),
            )
            for records, label in visual_groups:
                for record in records:
                    if int(record.get("page_number", 0)) != page_record.page_number:
                        continue
                    bbox = record.get("bbox")
                    if isinstance(bbox, Mapping):
                        bbox = [bbox.get(key) for key in ("x0", "y0", "x1", "y1")]
                    if (
                        not isinstance(bbox, Sequence)
                        or isinstance(bbox, (str, bytes))
                        or len(bbox) != 4
                        or any(not isinstance(value, int | float) for value in bbox)
                    ):
                        continue
                    rect = pymupdf.Rect(*bbox)
                    shape.draw_rect(rect)
                    identifier = (
                        record.get("vector_visual_id")
                        or record.get("canonical_figure_id")
                        or record.get("table_id")
                        or record.get("classification_id")
                        or label
                    )
                    shape.insert_text(
                        (rect.x0, min(page.rect.height - 4, rect.y1 + 6)),
                        f"{label}:{identifier}",
                        fontsize=5,
                        color=(0, 0, 1),
                    )
            shape.finish(color=(0, 0, 0), width=0.5)
            shape.commit(overlay=True)
            zoom = dpi / 72.0
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            pixmap.save(output_dir / f"page_{page_record.page_number:04d}.png")
