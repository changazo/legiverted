from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

import pymupdf

from legiverted.models import (
    BoundingBox,
    EmbeddedImageRecord,
    NormalizationConfig,
    PageRecord,
    TextBlock,
    TextLine,
    TextSpan,
)
from legiverted.normalize.text import normalize_text
from legiverted.reconcile.page_numbering import (
    detect_page_number_candidates,
    reconcile_printed_page_labels,
)
from legiverted.utils import relative_posix, sha256_bytes


def native_character_counts(path: Path) -> list[int]:
    with pymupdf.open(path) as document:
        return [len(page.get_text("text", sort=True).strip()) for page in document]


def _bbox(value: Any) -> BoundingBox:
    x0, y0, x1, y1 = (float(number) for number in value)
    return BoundingBox(x0=x0, y0=y0, x1=x1, y1=y1)


def _text_block_from_dict(page_number: int, block_index: int, raw: dict[str, Any]) -> TextBlock:
    lines: list[TextLine] = []
    block_text_parts: list[str] = []
    for raw_line in raw.get("lines", []):
        spans: list[TextSpan] = []
        line_text_parts: list[str] = []
        for raw_span in raw_line.get("spans", []):
            text = str(raw_span.get("text", ""))
            line_text_parts.append(text)
            spans.append(
                TextSpan(
                    text=text,
                    bbox=_bbox(
                        raw_span.get("bbox", raw_line.get("bbox", raw.get("bbox", [0, 0, 0, 0])))
                    ),
                    font=str(raw_span.get("font")) if raw_span.get("font") is not None else None,
                    size=float(raw_span.get("size")) if raw_span.get("size") is not None else None,
                    flags=int(raw_span.get("flags")) if raw_span.get("flags") is not None else None,
                    color=int(raw_span.get("color")) if raw_span.get("color") is not None else None,
                )
            )
        line_text = "".join(line_text_parts)
        block_text_parts.append(line_text)
        lines.append(
            TextLine(
                bbox=_bbox(raw_line.get("bbox", raw.get("bbox", [0, 0, 0, 0]))),
                text=line_text,
                spans=spans,
            )
        )
    return TextBlock(
        block_id=f"P{page_number:04d}-B{block_index:04d}",
        page_number=page_number,
        block_index=block_index,
        physical_order_index=block_index - 1,
        bbox=_bbox(raw.get("bbox", [0, 0, 0, 0])),
        block_type="text",
        text="\n".join(block_text_parts).strip(),
        lines=lines,
    )


def _infer_caption(page_blocks: list[TextBlock], bboxes: list[list[float]]) -> str | None:
    if not bboxes:
        return None
    lowest = max(box[3] for box in bboxes)
    candidates: list[tuple[float, str]] = []
    for block in page_blocks:
        text = " ".join(block.text.split())
        if not text:
            continue
        if text.lower().startswith(("figure ", "fig. ", "fig ", "table ")):
            distance = abs(block.bbox.y0 - lowest)
            candidates.append((distance, text))
    return min(candidates, default=(0.0, ""))[1] or None


def _extract_embedded_images(
    document: pymupdf.Document,
    page_blocks: list[list[TextBlock]],
    figures_dir: Path,
    output_root: Path,
) -> list[EmbeddedImageRecord]:
    by_hash: dict[str, EmbeddedImageRecord] = {}
    placements: dict[str, dict[int, list[list[float]]]] = defaultdict(lambda: defaultdict(list))

    for page_index, page in enumerate(document):
        page_number = page_index + 1
        for image_info in page.get_images(full=True):
            xref = int(image_info[0])
            try:
                extracted = document.extract_image(xref)
            except Exception:
                continue
            data = extracted.get("image")
            if not isinstance(data, bytes) or not data:
                continue
            digest = sha256_bytes(data)
            extension = str(extracted.get("ext", "bin"))
            image_id = f"IMG-{digest[:16]}"
            if digest not in by_hash:
                target = figures_dir / f"embedded_{digest[:16]}.{extension}"
                target.write_bytes(data)
                by_hash[digest] = EmbeddedImageRecord(
                    image_id=image_id,
                    sha256=digest,
                    extension=extension,
                    width=int(extracted.get("width", 0)),
                    height=int(extracted.get("height", 0)),
                    page_numbers=[],
                    bboxes_by_page={},
                    path=relative_posix(target, output_root),
                )
            page_placements = placements[digest][page_number]
            try:
                rects = page.get_image_rects(xref, transform=False)
            except Exception:
                rects = []
            for rect in rects:
                page_placements.append(
                    [float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)]
                )

    records: list[EmbeddedImageRecord] = []
    for digest, record in sorted(by_hash.items()):
        page_map = placements.get(digest, {})
        record.page_numbers = sorted(page_map)
        record.bboxes_by_page = {str(page): boxes for page, boxes in sorted(page_map.items())}
        captions = [
            _infer_caption(page_blocks[page - 1], boxes)
            for page, boxes in page_map.items()
            if 0 < page <= len(page_blocks)
        ]
        record.inferred_caption = next((caption for caption in captions if caption), None)
        records.append(record)
    return records


def extract_document(
    pdf_path: Path,
    *,
    pdf_page_labels: list[str | None],
    output_root: Path,
    page_images_dir: Path,
    figures_dir: Path,
    render_pages: bool,
    render_dpi: int,
    extract_embedded_images: bool,
    normalization_config: NormalizationConfig,
    extraction_source: str,
) -> tuple[list[PageRecord], list[EmbeddedImageRecord]]:
    pages: list[PageRecord] = []
    page_blocks: list[list[TextBlock]] = []
    candidate_sets = []

    with pymupdf.open(pdf_path) as document:
        for page_index, page in enumerate(document):
            page_number = page_index + 1
            raw_text = page.get_text("text", sort=True)
            raw_dict = page.get_text("dict", sort=True)
            blocks: list[TextBlock] = []
            text_block_index = 0
            for raw_block in raw_dict.get("blocks", []):
                if int(raw_block.get("type", 0)) != 0:
                    continue
                text_block_index += 1
                blocks.append(_text_block_from_dict(page_number, text_block_index, raw_block))

            page_image_path: str | None = None
            if render_pages:
                zoom = render_dpi / 72.0
                pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
                target = page_images_dir / f"page_{page_number:04d}.png"
                pixmap.save(target)
                page_image_path = relative_posix(target, output_root)

            normalized = normalize_text(raw_text, normalization_config)
            record = PageRecord(
                page_index=page_index,
                page_number=page_number,
                pdf_page_label=(
                    pdf_page_labels[page_index] if page_index < len(pdf_page_labels) else None
                ),
                width=float(page.rect.width),
                height=float(page.rect.height),
                rotation=int(page.rotation),
                extraction_source="ocr_enriched"
                if extraction_source == "ocr_enriched"
                else "native",
                raw_text=raw_text,
                normalized_text=normalized,
                character_count=len(normalized),
                blocks=blocks,
                page_image_path=page_image_path,
            )
            pages.append(record)
            page_blocks.append(blocks)
            candidate_sets.append(
                detect_page_number_candidates(
                    blocks, float(page.rect.width), float(page.rect.height)
                )
            )

        printed_labels = reconcile_printed_page_labels(
            candidate_sets,
            pdf_page_labels=pdf_page_labels,
        )
        for page, printed_label in zip(pages, printed_labels, strict=True):
            page.printed_page_label = printed_label

        images = (
            _extract_embedded_images(document, page_blocks, figures_dir, output_root)
            if extract_embedded_images
            else []
        )

    image_ids_by_page: dict[int, list[str]] = defaultdict(list)
    for image in images:
        for page_number in image.page_numbers:
            image_ids_by_page[page_number].append(image.image_id)
    for page in pages:
        page.embedded_image_ids = sorted(image_ids_by_page.get(page.page_number, []))

    return pages, images
