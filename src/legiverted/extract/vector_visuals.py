from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, TypedDict, cast

import pymupdf

_FURNITURE_TEXT_RE = re.compile(
    r"\b(?:open\s+access|regular\s+article|crossmark|copyright|"
    r"submit\s+(?:your\s+)?(?:manuscript|article)|publisher|journal)\b",
    re.IGNORECASE,
)


class VectorVisualRecord(TypedDict):
    """JSON-serializable description of a candidate vector visual."""

    vector_visual_id: str
    source: str
    page_number: int
    bbox: list[float]
    drawing_indices: list[int]
    drawing_count: int
    primitive_count: int
    page_area_ratio: float
    text_line_overlap_count: int
    rotated_text_overlap_count: int
    rotated_text_overlap_ratio: float
    confidence: float
    risk_flags: list[str]


@dataclass(frozen=True, slots=True)
class VectorVisualDetectionConfig:
    """Thresholds for deterministic vector-region detection.

    Values are expressed in PDF points or ratios of the physical page. The
    defaults are deliberately conservative: a candidate must occupy a useful
    portion of the page and contain enough path primitives to be more than a
    rule, border, or small publisher mark.
    """

    cluster_gap_points: float = 12.0
    text_overlap_margin_points: float = 8.0
    min_page_area_ratio: float = 0.008
    min_dimension_points: float = 12.0
    min_primitive_count: int = 4
    line_thickness_points: float = 3.0
    decorative_aspect_ratio: float = 30.0
    page_edge_margin_ratio: float = 0.08


@dataclass(frozen=True, slots=True)
class _Drawing:
    index: int
    bbox: tuple[float, float, float, float]
    primitive_count: int
    item_types: tuple[tuple[str, int], ...]


@dataclass(frozen=True, slots=True)
class _TextLine:
    bbox: tuple[float, float, float, float]
    rotated: bool
    text: str


def _rounded_bbox(bbox: tuple[float, float, float, float]) -> list[float]:
    return [round(value, 3) for value in bbox]


def _clip_bbox(
    bbox: tuple[float, float, float, float],
    page_bbox: tuple[float, float, float, float],
) -> tuple[float, float, float, float] | None:
    x0 = max(bbox[0], page_bbox[0])
    y0 = max(bbox[1], page_bbox[1])
    x1 = min(bbox[2], page_bbox[2])
    y1 = min(bbox[3], page_bbox[3])
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)


def _drawing_bbox(
    raw_bbox: Any,
    *,
    stroke_width: float,
    page_bbox: tuple[float, float, float, float],
) -> tuple[float, float, float, float] | None:
    try:
        rect = pymupdf.Rect(raw_bbox)
        x0, y0, x1, y1 = float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)
    except (TypeError, ValueError):
        return None

    page_width = page_bbox[2] - page_bbox[0]
    page_height = page_bbox[3] - page_bbox[1]
    # Some producer-specific clipping constructs are reported by PyMuPDF as
    # rectangles extending tens of thousands of points past the media box.
    # Clamping those to the page would create a false page-sized visual. Other
    # paths in the same chart still provide its visible geometry, so ignore the
    # pathological primitive while allowing ordinary slight clipping.
    if (
        x0 < page_bbox[0] - page_width
        or x1 > page_bbox[2] + page_width
        or y0 < page_bbox[1] - page_height
        or y1 > page_bbox[3] + page_height
    ):
        return None

    padding = max(0.5, stroke_width / 2.0)
    if x1 - x0 < 0.5:
        x0 -= padding
        x1 += padding
    if y1 - y0 < 0.5:
        y0 -= padding
        y1 += padding
    return _clip_bbox((x0, y0, x1, y1), page_bbox)


def _item_types(items: list[Any]) -> tuple[tuple[str, int], ...]:
    counts: Counter[str] = Counter()
    for item in items:
        if isinstance(item, (tuple, list)) and item:
            counts[str(item[0])] += 1
        else:
            counts["unknown"] += 1
    return tuple(sorted(counts.items()))


def _extract_drawings(
    page: pymupdf.Page,
    page_bbox: tuple[float, float, float, float],
) -> list[_Drawing]:
    raw_drawings = cast(list[dict[str, Any]], page.get_drawings())
    drawings: list[_Drawing] = []
    for index, raw in enumerate(raw_drawings):
        raw_width = raw.get("width", 1.0)
        stroke_width = float(raw_width) if isinstance(raw_width, (int, float)) else 1.0
        bbox = _drawing_bbox(
            raw.get("rect"),
            stroke_width=stroke_width,
            page_bbox=page_bbox,
        )
        if bbox is None:
            continue
        raw_items = raw.get("items", [])
        items = raw_items if isinstance(raw_items, list) else []
        drawings.append(
            _Drawing(
                index=index,
                bbox=bbox,
                primitive_count=max(1, len(items)),
                item_types=_item_types(items),
            )
        )
    return drawings


def _extract_text_lines(page: pymupdf.Page) -> list[_TextLine]:
    raw_page = cast(dict[str, Any], page.get_text("dict", sort=False))
    lines: list[_TextLine] = []
    for block in raw_page.get("blocks", []):
        if not isinstance(block, dict) or int(block.get("type", 0)) != 0:
            continue
        for line in block.get("lines", []):
            if not isinstance(line, dict):
                continue
            raw_bbox = line.get("bbox")
            try:
                rect = pymupdf.Rect(raw_bbox)
                bbox = (float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1))
            except (TypeError, ValueError):
                continue
            raw_direction = line.get("dir", (1.0, 0.0))
            if isinstance(raw_direction, (tuple, list)) and len(raw_direction) >= 2:
                dx, dy = float(raw_direction[0]), float(raw_direction[1])
            else:
                dx, dy = 1.0, 0.0
            rotated = abs(dx - 1.0) > 0.02 or abs(dy) > 0.02
            spans = line.get("spans", [])
            text = " ".join(
                str(span.get("text", "")).strip()
                for span in spans
                if isinstance(span, dict) and str(span.get("text", "")).strip()
            )
            lines.append(_TextLine(bbox=bbox, rotated=rotated, text=text))
    return lines


def _axis_gap(
    first_start: float,
    first_end: float,
    second_start: float,
    second_end: float,
) -> float:
    if first_end < second_start:
        return second_start - first_end
    if second_end < first_start:
        return first_start - second_end
    return 0.0


def _near(
    first: tuple[float, float, float, float],
    second: tuple[float, float, float, float],
    gap: float,
) -> bool:
    return (
        _axis_gap(first[0], first[2], second[0], second[2]) <= gap
        and _axis_gap(first[1], first[3], second[1], second[3]) <= gap
    )


def _clusters(drawings: list[_Drawing], gap: float) -> list[list[_Drawing]]:
    if not drawings:
        return []

    parents = list(range(len(drawings)))

    def find(index: int) -> int:
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    def union(first: int, second: int) -> None:
        first_root = find(first)
        second_root = find(second)
        if first_root != second_root:
            parents[second_root] = first_root

    ordered = sorted(range(len(drawings)), key=lambda index: drawings[index].bbox[0])
    for offset, first_index in enumerate(ordered):
        first = drawings[first_index]
        for second_index in ordered[offset + 1 :]:
            second = drawings[second_index]
            if second.bbox[0] > first.bbox[2] + gap:
                break
            if _near(first.bbox, second.bbox, gap):
                union(first_index, second_index)

    grouped: dict[int, list[_Drawing]] = {}
    for index, drawing in enumerate(drawings):
        grouped.setdefault(find(index), []).append(drawing)
    return [
        sorted(cluster, key=lambda drawing: drawing.index)
        for cluster in sorted(grouped.values(), key=lambda value: min(item.index for item in value))
    ]


def _union_bbox(drawings: list[_Drawing]) -> tuple[float, float, float, float]:
    return (
        min(drawing.bbox[0] for drawing in drawings),
        min(drawing.bbox[1] for drawing in drawings),
        max(drawing.bbox[2] for drawing in drawings),
        max(drawing.bbox[3] for drawing in drawings),
    )


def _expanded_bbox(
    bbox: tuple[float, float, float, float],
    margin: float,
) -> tuple[float, float, float, float]:
    return (bbox[0] - margin, bbox[1] - margin, bbox[2] + margin, bbox[3] + margin)


def _overlaps(
    first: tuple[float, float, float, float],
    second: tuple[float, float, float, float],
) -> bool:
    return min(first[2], second[2]) > max(first[0], second[0]) and min(first[3], second[3]) > max(
        first[1], second[1]
    )


def _confidence(
    *,
    primitive_count: int,
    drawing_count: int,
    page_area_ratio: float,
    rotated_text_count: int,
    aspect_ratio: float,
) -> float:
    primitive_score = min(1.0, math.log1p(primitive_count) / math.log(61.0))
    drawing_score = min(1.0, drawing_count / 20.0)
    area_score = min(1.0, page_area_ratio / 0.20)
    rotated_score = min(1.0, rotated_text_count / 5.0)
    score = (
        0.30
        + 0.25 * primitive_score
        + 0.10 * drawing_score
        + 0.25 * area_score
        + 0.10 * rotated_score
    )
    if aspect_ratio >= 12.0:
        score -= 0.15
    return round(max(0.0, min(1.0, score)), 4)


def _stable_id(
    *,
    page_number: int,
    bbox: tuple[float, float, float, float],
    drawings: list[_Drawing],
) -> str:
    drawing_signatures = [
        {
            "bbox": _rounded_bbox(drawing.bbox),
            "primitive_count": drawing.primitive_count,
            "item_types": list(drawing.item_types),
        }
        for drawing in sorted(
            drawings,
            key=lambda item: (item.bbox, item.primitive_count, item.item_types),
        )
    ]
    payload = {
        "detector_version": 1,
        "page_number": page_number,
        "bbox": _rounded_bbox(bbox),
        "drawings": drawing_signatures,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()[:16]
    return f"VEC-P{page_number:04d}-{digest}"


def _likely_page_furniture(
    *,
    page_number: int,
    page_bbox: tuple[float, float, float, float],
    bbox: tuple[float, float, float, float],
    primitive_count: int,
    drawing_count: int,
    overlapping_lines: list[_TextLine],
    rotated_count: int,
) -> bool:
    """Identify edge-zone editorial/promotional vector furniture.

    The candidate is still emitted, with its geometry and drawing provenance,
    but downstream canonicalization can keep it out of the scholarly figure
    inventory.  Signals deliberately combine page zone with either explicit
    furniture vocabulary or outline-heavy, text-free promotional artwork.
    """

    page_width = page_bbox[2] - page_bbox[0]
    page_height = page_bbox[3] - page_bbox[1]
    width_ratio = (bbox[2] - bbox[0]) / max(page_width, 1.0)
    height_ratio = (bbox[3] - bbox[1]) / max(page_height, 1.0)
    top_ratio = (bbox[1] - page_bbox[1]) / max(page_height, 1.0)
    bottom_ratio = (bbox[3] - page_bbox[1]) / max(page_height, 1.0)
    text = " ".join(line.text for line in overlapping_lines if line.text)
    top_editorial_banner = (
        page_number == 1
        and top_ratio <= 0.12
        and bottom_ratio <= 0.19
        and width_ratio >= 0.55
        and height_ratio <= 0.12
        and rotated_count == 0
        and bool(_FURNITURE_TEXT_RE.search(text))
    )
    average_primitives = primitive_count / max(drawing_count, 1)
    bottom_outlined_promotion = (
        top_ratio >= 0.65
        and bottom_ratio >= 0.90
        and not overlapping_lines
        and drawing_count >= 8
        and average_primitives >= 32.0
    )
    return top_editorial_banner or bottom_outlined_promotion


def detect_vector_visual_regions(
    page: pymupdf.Page,
    *,
    page_number: int,
    config: VectorVisualDetectionConfig | None = None,
) -> list[VectorVisualRecord]:
    """Detect candidate scholarly vector-visual regions on one PDF page.

    PyMuPDF path records are clustered by geometric proximity. Thin rules,
    borders, and tiny logo-like clusters are discarded. Returned dictionaries
    contain only JSON-native values and remain stable when the same PDF page is
    reopened and processed again.

    ``rotated_text_overlap_ratio`` is the share of text lines overlapping the
    candidate region that are not horizontal left-to-right lines.
    """

    active_config = config or VectorVisualDetectionConfig()
    page_rect = pymupdf.Rect(page.rect)
    page_bbox = (
        float(page_rect.x0),
        float(page_rect.y0),
        float(page_rect.x1),
        float(page_rect.y1),
    )
    page_width = page_bbox[2] - page_bbox[0]
    page_height = page_bbox[3] - page_bbox[1]
    page_area = page_width * page_height
    if page_area <= 0:
        return []

    drawings = _extract_drawings(page, page_bbox)
    text_lines = _extract_text_lines(page)
    records: list[VectorVisualRecord] = []

    for cluster in _clusters(drawings, active_config.cluster_gap_points):
        bbox = _union_bbox(cluster)
        width = bbox[2] - bbox[0]
        height = bbox[3] - bbox[1]
        region_area = width * height
        page_area_ratio = region_area / page_area
        primitive_count = sum(drawing.primitive_count for drawing in cluster)
        drawing_count = len(cluster)
        minor_dimension = min(width, height)
        major_dimension = max(width, height)
        aspect_ratio = major_dimension / max(minor_dimension, 0.001)

        is_thin_furniture = (
            minor_dimension <= active_config.line_thickness_points
            and aspect_ratio >= active_config.decorative_aspect_ratio
        )
        is_small_extreme_region = page_area_ratio < 0.02 and aspect_ratio >= 8.0
        is_tiny = (
            page_area_ratio < active_config.min_page_area_ratio
            or width < active_config.min_dimension_points
            or height < active_config.min_dimension_points
        )
        lacks_structure = primitive_count < active_config.min_primitive_count
        overlap_bbox = _expanded_bbox(bbox, active_config.text_overlap_margin_points)
        overlapping_lines = [line for line in text_lines if _overlaps(line.bbox, overlap_bbox)]
        rotated_count = sum(line.rotated for line in overlapping_lines)
        overlap_count = len(overlapping_lines)
        is_simple_text_container = (
            drawing_count <= 2
            and primitive_count <= 12
            and overlap_count >= 10
            and rotated_count == 0
        )
        if (
            is_thin_furniture
            or is_small_extreme_region
            or is_tiny
            or lacks_structure
            or is_simple_text_container
        ):
            continue

        rotated_ratio = rotated_count / overlap_count if overlap_count else 0.0
        confidence = _confidence(
            primitive_count=primitive_count,
            drawing_count=drawing_count,
            page_area_ratio=page_area_ratio,
            rotated_text_count=rotated_count,
            aspect_ratio=aspect_ratio,
        )

        likely_furniture = _likely_page_furniture(
            page_number=page_number,
            page_bbox=page_bbox,
            bbox=bbox,
            primitive_count=primitive_count,
            drawing_count=drawing_count,
            overlapping_lines=overlapping_lines,
            rotated_count=rotated_count,
        )
        if likely_furniture:
            # Pipeline labels sub-0.58 candidates as decorative.  Keep a small
            # margin below that contract while retaining the raw record.
            confidence = min(confidence, 0.55)

        risk_flags: list[str] = []
        if rotated_count:
            risk_flags.append("ROTATED_TEXT_OVERLAP")
        if overlap_count >= 20:
            risk_flags.append("TEXT_DENSE_VECTOR_REGION")
        if page_area_ratio >= 0.50:
            risk_flags.append("PAGE_DOMINANT_VECTOR_REGION")
        if aspect_ratio >= 12.0:
            risk_flags.append("EXTREME_ASPECT_RATIO")
        edge_margin_x = page_width * active_config.page_edge_margin_ratio
        edge_margin_y = page_height * active_config.page_edge_margin_ratio
        if (
            bbox[0] <= page_bbox[0] + edge_margin_x
            or bbox[1] <= page_bbox[1] + edge_margin_y
            or bbox[2] >= page_bbox[2] - edge_margin_x
            or bbox[3] >= page_bbox[3] - edge_margin_y
        ):
            risk_flags.append("PAGE_EDGE_PROXIMITY")
        if confidence < 0.65:
            risk_flags.append("LOW_CONFIDENCE_VECTOR_REGION")
        if likely_furniture:
            risk_flags.append("LIKELY_PAGE_FURNITURE")

        records.append(
            VectorVisualRecord(
                vector_visual_id=_stable_id(
                    page_number=page_number,
                    bbox=bbox,
                    drawings=cluster,
                ),
                source="pymupdf_vector_drawings",
                page_number=page_number,
                bbox=_rounded_bbox(bbox),
                drawing_indices=sorted(drawing.index for drawing in cluster),
                drawing_count=drawing_count,
                primitive_count=primitive_count,
                page_area_ratio=round(page_area_ratio, 6),
                text_line_overlap_count=overlap_count,
                rotated_text_overlap_count=rotated_count,
                rotated_text_overlap_ratio=round(rotated_ratio, 6),
                confidence=confidence,
                risk_flags=sorted(risk_flags),
            )
        )

    return sorted(records, key=lambda record: (record["bbox"][1], record["bbox"][0]))
