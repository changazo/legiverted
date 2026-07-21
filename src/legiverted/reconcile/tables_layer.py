from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from legiverted.export.tables import (
    CanonicalTable,
    TableCell,
    build_table_crop_metadata,
    export_table_bundle,
    table_from_docling,
)
from legiverted.models import BoundingBox, CanonicalTableRecord, OCRRegionRecord, PageRecord
from legiverted.utils import relative_posix

_FIGURE_CAPTION_RE = re.compile(r"^\s*(?:fig(?:ure)?)[\s.:]*\d+\b", re.IGNORECASE)
_TABLE_CAPTION_RE = re.compile(r"^\s*table[\s.:]*\d+\b", re.IGNORECASE)
_NARRATIVE_TABLE_REFERENCE_RE = re.compile(
    r"^\s*table[\s.:]*\d+\s+(?:shows?|reports?|presents?|lists?|summari[sz]es?|"
    r"contains?|gives?|provides?|compares?|illustrates?)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class TableLayerResult:
    canonical_tables: tuple[CanonicalTable, ...]
    structured_rows: tuple[dict[str, Any], ...]
    qa_records: tuple[CanonicalTableRecord, ...]
    anchors_by_page: dict[int, list[str]]


def _reference(value: Any) -> str | None:
    if isinstance(value, Mapping):
        reference = value.get("$ref")
        return str(reference) if reference else None
    return None


def _caption_for_table(
    raw_table: Mapping[str, Any],
    document: Mapping[str, Any],
    page_number: int,
    page_height: float,
) -> tuple[str | None, str | None, tuple[float, float, float, float] | None]:
    texts = document.get("texts", [])
    by_ref = (
        {
            str(item.get("self_ref")): item
            for item in texts
            if isinstance(item, Mapping) and item.get("self_ref")
        }
        if isinstance(texts, Sequence)
        else {}
    )
    captions = raw_table.get("captions", [])
    if not isinstance(captions, Sequence) or isinstance(captions, (str, bytes)):
        return None, None, None
    for caption_ref in captions:
        reference = _reference(caption_ref)
        item = by_ref.get(reference or "")
        if not isinstance(item, Mapping):
            continue
        text = str(item.get("text") or item.get("orig") or "").strip()
        prov = item.get("prov", [])
        bbox = None
        if isinstance(prov, Sequence) and prov and isinstance(prov[0], Mapping):
            provenance_page = prov[0].get("page_no")
            try:
                if provenance_page is not None and int(provenance_page) != page_number:
                    continue
            except (TypeError, ValueError):
                continue
            bbox = _top_left_bbox(prov[0], page_height)
        return text or None, reference, bbox
    return None, None, None


def _raw_bbox(value: Any) -> tuple[float, float, float, float] | None:
    if not isinstance(value, Mapping):
        return None
    try:
        left = float(value.get("l", value.get("left")))
        right = float(value.get("r", value.get("right")))
        top = float(value.get("t", value.get("top")))
        bottom = float(value.get("b", value.get("bottom")))
    except (TypeError, ValueError):
        return None
    return left, min(top, bottom), right, max(top, bottom)


def _top_left_bbox(
    provenance: Mapping[str, Any], page_height: float
) -> tuple[float, float, float, float] | None:
    bbox = provenance.get("bbox")
    parsed = _raw_bbox(bbox)
    if parsed is None:
        return None
    left, top, right, bottom = parsed
    origin = str(
        provenance.get(
            "coord_origin",
            bbox.get("coord_origin", "TOPLEFT") if isinstance(bbox, Mapping) else "TOPLEFT",
        )
    ).upper()
    if "BOTTOM" in origin:
        converted_top = page_height - bottom
        converted_bottom = page_height - top
        top, bottom = min(converted_top, converted_bottom), max(converted_top, converted_bottom)
    return left, top, right, bottom


def _intersection_ratio(left: tuple[float, float, float, float], right: BoundingBox) -> float:
    width = max(0.0, min(left[2], right.x1) - max(left[0], right.x0))
    height = max(0.0, min(left[3], right.y1) - max(left[1], right.y0))
    intersection = width * height
    denominator = max(1.0, (left[2] - left[0]) * (left[3] - left[1]))
    return intersection / denominator


def _horizontal_overlap(
    left: tuple[float, float, float, float],
    right: tuple[float, float, float, float],
) -> float:
    overlap = max(0.0, min(left[2], right[2]) - max(left[0], right[0]))
    denominator = min(left[2] - left[0], right[2] - right[0])
    return overlap / denominator if denominator > 0 else 0.0


def _spatial_caption_for_table(
    *,
    document: Mapping[str, Any],
    page_number: int,
    page_height: float,
    table_bbox: tuple[float, float, float, float],
) -> tuple[str, str, tuple[float, float, float, float], str] | None:
    """Resolve an unlinked nearby table/figure caption deterministically.

    Table captions are accepted immediately above (preferred) or below the
    region.  A nearby Figure caption is returned as a stronger signal that a
    Docling ``table`` is actually diagram content and must not become a
    canonical scholarly table.
    """

    texts = document.get("texts", [])
    if not isinstance(texts, Sequence) or isinstance(texts, (str, bytes)):
        return None
    candidates: list[tuple[float, str, str, tuple[float, float, float, float], str]] = []
    max_table_gap = max(30.0, page_height * 0.075)
    max_figure_gap = max(42.0, page_height * 0.12)
    for index, raw_text in enumerate(texts):
        if not isinstance(raw_text, Mapping):
            continue
        text = str(raw_text.get("text") or raw_text.get("orig") or "").strip()
        kind = (
            "figure"
            if _FIGURE_CAPTION_RE.match(text)
            else "table"
            if _TABLE_CAPTION_RE.match(text) and not _NARRATIVE_TABLE_REFERENCE_RE.match(text)
            else None
        )
        if kind is None:
            continue
        provenance_values = raw_text.get("prov", [])
        if (
            not isinstance(provenance_values, Sequence)
            or not provenance_values
            or not isinstance(provenance_values[0], Mapping)
        ):
            continue
        provenance = provenance_values[0]
        provenance_page = provenance.get("page_no")
        if provenance_page is None:
            continue
        try:
            if int(provenance_page) != page_number:
                continue
        except (TypeError, ValueError):
            continue
        caption_bbox = _top_left_bbox(provenance, page_height)
        if caption_bbox is None:
            continue
        overlap = _horizontal_overlap(table_bbox, caption_bbox)
        if overlap < 0.25:
            continue
        above_gap = table_bbox[1] - caption_bbox[3]
        below_gap = caption_bbox[1] - table_bbox[3]
        if kind == "table":
            if 0.0 <= above_gap <= max_table_gap:
                gap = above_gap
                orientation_bonus = 0.10
            elif 0.0 <= below_gap <= max_table_gap:
                gap = below_gap
                orientation_bonus = 0.0
            else:
                continue
            max_gap = max_table_gap
        else:
            if not (-8.0 <= below_gap <= max_figure_gap):
                continue
            gap = max(0.0, below_gap)
            orientation_bonus = 0.10
            max_gap = max_figure_gap
        score = 0.52 + 0.25 * overlap + 0.13 * (1.0 - gap / max_gap) + orientation_bonus
        reference = str(raw_text.get("self_ref") or f"#/texts/{index}")
        candidates.append((score, reference, text, caption_bbox, kind))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item[0], item[1]))
    _score, reference, text, caption_bbox, kind = candidates[0]
    return text, reference, caption_bbox, kind


def _ocr_fallback_table(
    *,
    table_id: str,
    page_number: int,
    bbox: tuple[float, float, float, float],
    caption: str | None,
    caption_id: str | None,
    caption_bbox: tuple[float, float, float, float] | None,
    provenance: Mapping[str, Any],
    crop: Any,
    ocr_regions: Sequence[OCRRegionRecord],
) -> CanonicalTable | None:
    candidates = [
        region
        for region in ocr_regions
        if region.page_number == page_number
        and region.ocr_succeeded
        and not region.low_confidence
        and region.text.strip()
        and _intersection_ratio(bbox, region.bbox) >= 0.25
    ]
    if not candidates:
        return None
    text = "\n".join(region.text.strip() for region in candidates)
    return CanonicalTable(
        table_id=table_id,
        page_number=page_number,
        bbox=bbox,
        cells=(TableCell(row=0, column=0, text=text, derived_from_ocr=True),),
        row_count=1,
        column_count=1,
        caption=caption,
        caption_id=caption_id,
        caption_bbox=caption_bbox,
        source_provenance=(dict(provenance),),
        confidence=min(
            0.65,
            min((region.confidence or 0.0) / 100.0 for region in candidates),
        ),
        structural_warnings=("OCR_DERIVED_UNSTRUCTURED_TABLE",),
        crop=crop,
    )


def build_table_layer(
    document: Mapping[str, Any] | None,
    *,
    docling_table_assets: Sequence[Mapping[str, Any]],
    pages: Sequence[PageRecord],
    ocr_regions: Sequence[OCRRegionRecord],
    output_dir: Path,
    output_root: Path,
) -> TableLayerResult:
    if document is None:
        return TableLayerResult((), (), (), {})
    raw_tables = document.get("tables", [])
    if not isinstance(raw_tables, Sequence) or isinstance(raw_tables, (str, bytes)):
        return TableLayerResult((), (), (), {})
    page_heights = {page.page_number: page.height for page in pages}
    assets_by_ref = {
        str(asset.get("self_ref")): asset for asset in docling_table_assets if asset.get("self_ref")
    }
    canonical: list[CanonicalTable] = []
    structured_rows: list[dict[str, Any]] = []
    qa_records: list[CanonicalTableRecord] = []
    anchors: dict[int, list[str]] = {}
    for index, raw in enumerate(raw_tables, 1):
        if not isinstance(raw, Mapping):
            continue
        provenance_values = raw.get("prov", [])
        if (
            not isinstance(provenance_values, Sequence)
            or not provenance_values
            or not isinstance(provenance_values[0], Mapping)
        ):
            continue
        provenance = provenance_values[0]
        page_number_value = provenance.get("page_no")
        if page_number_value is None:
            continue
        try:
            page_number = int(page_number_value)
        except (TypeError, ValueError):
            continue
        page_height = page_heights.get(page_number)
        if page_height is None:
            continue
        bbox = _top_left_bbox(provenance, page_height)
        if bbox is None:
            continue
        table_id = f"TABLE-P{page_number:04d}-{index:03d}"
        self_ref = str(raw.get("self_ref") or f"#/tables/{index - 1}")
        asset = assets_by_ref.get(self_ref)
        crop = None
        if asset and asset.get("path"):
            crop = build_table_crop_metadata(
                page_number=page_number,
                bbox=bbox,
                path=str(asset["path"]),
                source="docling_provenance_crop",
            )
        caption, caption_id, caption_bbox = _caption_for_table(
            raw,
            document,
            page_number,
            page_height,
        )
        caption_resolution = "docling_explicit" if caption else None
        if caption is None:
            spatial_caption = _spatial_caption_for_table(
                document=document,
                page_number=page_number,
                page_height=page_height,
                table_bbox=bbox,
            )
            if spatial_caption is not None:
                caption, caption_id, caption_bbox, spatial_kind = spatial_caption
                caption_resolution = f"spatial_{spatial_kind}_caption"
        # Docling occasionally labels a text-heavy scholarly figure as a table.
        # A resolved Figure N caption is stronger evidence than that local label;
        # retain the raw extractor record but do not invent a canonical table.
        if caption and _FIGURE_CAPTION_RE.match(caption):
            continue
        source_provenance = {
            "extractor": "docling",
            "self_ref": self_ref,
            "page_number": page_number,
            "bbox": list(bbox),
            "caption_resolution": caption_resolution,
        }
        resolved_table: CanonicalTable | None
        try:
            resolved_table = table_from_docling(
                raw,
                table_id=table_id,
                page_number=page_number,
                bbox=bbox,
                caption=caption,
                caption_id=caption_id,
                caption_bbox=caption_bbox,
                source_provenance=(source_provenance,),
                confidence=0.9 if caption_resolution != "spatial_table_caption" else 0.86,
                crop=crop,
            )
        except ValueError as exc:
            resolved_table = _ocr_fallback_table(
                table_id=table_id,
                page_number=page_number,
                bbox=bbox,
                caption=caption,
                caption_id=caption_id,
                caption_bbox=caption_bbox,
                provenance=source_provenance,
                crop=crop,
                ocr_regions=ocr_regions,
            )
            if resolved_table is None:
                qa_records.append(
                    CanonicalTableRecord(
                        table_id=table_id,
                        page_number=page_number,
                        caption=caption,
                        bbox=BoundingBox(x0=bbox[0], y0=bbox[1], x1=bbox[2], y1=bbox[3]),
                        source_extractors=["docling"],
                        warnings=["TABLE_STRUCTURE_MISSING", str(exc)],
                    )
                )
                anchors.setdefault(page_number, []).append(
                    f"[CANONICAL_TABLE id={table_id} status=unresolved]"
                )
                continue
        table = resolved_table
        if table.caption is None:
            table = replace(
                table,
                confidence=min(table.confidence, 0.72),
                structural_warnings=tuple(
                    dict.fromkeys((*table.structural_warnings, "TABLE_CAPTION_ASSOCIATION_RISK"))
                ),
            )
        export_paths = export_table_bundle(table, output_dir)
        row = table.as_dict()
        row["exports"] = {
            key: relative_posix(Path(value), output_root) if value else None
            for key, value in export_paths.as_dict().items()
        }
        structured_rows.append(row)
        canonical.append(table)
        matrix = [["" for _ in range(table.column_count)] for _ in range(table.row_count)]
        for cell in table.cells:
            matrix[cell.row][cell.column] = cell.text
        qa_records.append(
            CanonicalTableRecord(
                table_id=table.table_id,
                page_number=table.page_number,
                caption=table.caption,
                bbox=BoundingBox(
                    x0=table.bbox[0], y0=table.bbox[1], x1=table.bbox[2], y1=table.bbox[3]
                ),
                source_extractors=["docling"],
                cells=matrix,
                json_path=relative_posix(export_paths.json_path, output_root),
                markdown_path=relative_posix(export_paths.markdown_path, output_root),
                csv_path=(
                    relative_posix(export_paths.csv_path, output_root)
                    if export_paths.csv_path
                    else None
                ),
                html_path=relative_posix(export_paths.html_path, output_root),
                crop_path=crop.path if crop else None,
                confidence=table.confidence,
                warnings=list(table.structural_warnings),
            )
        )
        anchors.setdefault(page_number, []).append(
            f"[CANONICAL_TABLE id={table.table_id} json={relative_posix(export_paths.json_path, output_root)} "
            f"markdown={relative_posix(export_paths.markdown_path, output_root)} "
            f"html={relative_posix(export_paths.html_path, output_root)}]"
        )
    return TableLayerResult(
        canonical_tables=tuple(canonical),
        structured_rows=tuple(structured_rows),
        qa_records=tuple(qa_records),
        anchors_by_page=anchors,
    )
