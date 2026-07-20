from __future__ import annotations

from itertools import pairwise
from pathlib import Path

import pymupdf

from legiverted.models import OCRRegionRecord, PageRecord


def render_overlays(
    source_pdf: Path,
    pages: list[PageRecord],
    output_dir: Path,
    dpi: int = 150,
    ocr_regions: list[OCRRegionRecord] | None = None,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    with pymupdf.open(source_pdf) as document:
        for page_record in pages:
            page = document[page_record.page_number - 1]
            shape = page.new_shape()
            ordered_centers: list[tuple[float, float]] = []
            for block in page_record.blocks:
                rect = pymupdf.Rect(*block.bbox.as_list())
                shape.draw_rect(rect)
                semantic_label = (
                    f" S{block.semantic_order_index:03d}" if block.semantic_order_index is not None else " S?"
                )
                role_label = f" {block.role}" if block.role != "unknown" else ""
                shape.insert_text(
                    (rect.x0, max(6, rect.y0 - 2)),
                    f"{block.block_id}{semantic_label}{role_label}",
                    fontsize=5,
                )
                if block.semantic_order_index is not None and not block.excluded_from_semantic:
                    ordered_centers.append(
                        ((rect.x0 + rect.x1) / 2.0, (rect.y0 + rect.y1) / 2.0)
                    )
            for start, end in pairwise(ordered_centers):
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
            shape.finish(color=(0, 0, 0), width=0.5)
            shape.commit(overlay=True)
            zoom = dpi / 72.0
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            pixmap.save(output_dir / f"page_{page_record.page_number:04d}.png")
