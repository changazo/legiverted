from __future__ import annotations

from pathlib import Path

import pymupdf

from legiverted.models import PageRecord


def render_overlays(source_pdf: Path, pages: list[PageRecord], output_dir: Path, dpi: int = 150) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    with pymupdf.open(source_pdf) as document:
        for page_record in pages:
            page = document[page_record.page_number - 1]
            shape = page.new_shape()
            for block in page_record.blocks:
                rect = pymupdf.Rect(*block.bbox.as_list())
                shape.draw_rect(rect)
                shape.insert_text(
                    (rect.x0, max(6, rect.y0 - 2)),
                    block.block_id,
                    fontsize=5,
                )
            shape.finish(color=(0, 0, 0), width=0.5)
            shape.commit(overlay=True)
            zoom = dpi / 72.0
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            pixmap.save(output_dir / f"page_{page_record.page_number:04d}.png")
