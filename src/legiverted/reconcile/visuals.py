from __future__ import annotations

import importlib
import re
import unicodedata
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

BBox = tuple[float, float, float, float]
PageSize = tuple[float, float]

_FIGURE_CAPTION_RE = re.compile(
    r"^\s*(?:figure|fig\.?)[\s\u00a0]+(?P<number>[A-Za-z]?\d+(?:[.\-][A-Za-z0-9]+)*|[IVXLCDM]+)\b",
    re.IGNORECASE,
)
_CAPTION_FIELDS = ("resolved_caption", "caption_text", "inferred_caption", "caption")
_PANEL_TERM_RE = re.compile(r"\b(?:panels?|subplots?)\b", re.IGNORECASE)
_PANEL_DIRECTION_RE = re.compile(
    r"\b(left|right|cent(?:er|re)|middle|top|bottom|upper|lower)\b",
    re.IGNORECASE,
)
_PANEL_LABEL_RE = re.compile(r"\(([a-h])\)", re.IGNORECASE)
_PANEL_COUNT_RE = re.compile(
    r"\b(one|two|three|four|five|six|seven|eight|\d+)\s+(?:panels?|subplots?)\b",
    re.IGNORECASE,
)
_SUBFIGURE_REFERENCE_RE = re.compile(
    r"\b(?:fig(?:ure)?\.?\s*)?(?P<number>\d+)\s*[.\-]?(?P<label>[a-h])\b",
    re.IGNORECASE,
)
_NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
}


@dataclass(frozen=True)
class CaptionCandidate:
    caption_id: str
    page_number: int
    text: str
    bbox: BBox | None = None
    source: str = "semantic_block"


@dataclass(frozen=True)
class _Placement:
    asset_id: str
    placement_id: str
    raw_index: int
    source: str
    label: str
    page_number: int
    bbox: BBox | None
    path: str | None
    sha256: str | None
    perceptual_hash: str | None
    intrinsic_width: int | None
    intrinsic_height: int | None
    explicit_captions: tuple[CaptionCandidate, ...]
    risk_flags: tuple[str, ...]
    drawing_count: int | None
    primitive_count: int | None
    text_line_overlap_count: int | None
    picture_classifications: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class _CaptionMatch:
    caption: CaptionCandidate
    score: float
    method: str


@dataclass(frozen=True)
class FigureCanonicalizationResult:
    """Canonical scholarly figures plus links to every raw visual asset.

    ``canonical_figures`` and ``issues`` contain JSON-ready dictionaries so the
    result can be written directly with the project's existing JSON helpers.
    Raw assets are never altered by this component.
    """

    raw_visual_asset_count: int
    canonical_figures: tuple[dict[str, Any], ...]
    unassigned_asset_ids: tuple[str, ...]
    issues: tuple[dict[str, Any], ...]

    @property
    def canonical_figure_count(self) -> int:
        return len(self.canonical_figures)

    def as_dict(self) -> dict[str, Any]:
        return {
            "visual_asset_count": self.raw_visual_asset_count,
            "canonical_figure_count": self.canonical_figure_count,
            "canonical_figures": list(self.canonical_figures),
            "unassigned_asset_ids": list(self.unassigned_asset_ids),
            "issues": list(self.issues),
        }


class _DisjointSet:
    def __init__(self, size: int) -> None:
        self.parents = list(range(size))

    def find(self, value: int) -> int:
        while self.parents[value] != value:
            self.parents[value] = self.parents[self.parents[value]]
            value = self.parents[value]
        return value

    def union(self, left: int, right: int) -> None:
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root != right_root:
            self.parents[max(left_root, right_root)] = min(left_root, right_root)


def _normalized_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized


def _caption_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _normalized_text(value).casefold()).strip()


def _figure_number(value: str) -> str | None:
    match = _FIGURE_CAPTION_RE.match(value)
    if not match:
        return None
    number = match.group("number").casefold().strip(".-")
    # Panel suffixes are governed by the same scholarly figure caption.
    return re.sub(r"(?<=\d)[.\-]?[a-z]$", "", number)


def _as_bbox(value: Any) -> BBox | None:
    if isinstance(value, Mapping):
        values = (
            value.get("x0", value.get("l", value.get("left"))),
            value.get("y0", value.get("t", value.get("top"))),
            value.get("x1", value.get("r", value.get("right"))),
            value.get("y1", value.get("b", value.get("bottom"))),
        )
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)) and len(value) == 4:
        values = tuple(value)
    else:
        return None
    if any(item is None for item in values):
        return None
    try:
        x0, y0, x1, y1 = (float(item) for item in values)
    except (TypeError, ValueError):
        return None
    if x1 <= x0 or y1 <= y0:
        return None
    return x0, y0, x1, y1


def _page_size(value: Any) -> PageSize | None:
    if isinstance(value, Mapping):
        width = value.get("width")
        height = value.get("height")
        if width is None or height is None:
            return None
        try:
            return float(width), float(height)
        except (TypeError, ValueError):
            return None
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)) and len(value) == 2:
        try:
            return float(value[0]), float(value[1])
        except (TypeError, ValueError):
            return None
    return None


def _caption_from_mapping(value: Mapping[str, Any], fallback_id: str) -> CaptionCandidate | None:
    text_value = value.get("text", value.get("caption_text", value.get("resolved_caption")))
    page_value = value.get("page_number", value.get("page"))
    if text_value is None or page_value is None:
        return None
    text = _normalized_text(str(text_value))
    if not text or _figure_number(text) is None:
        return None
    try:
        page_number = int(page_value)
    except (TypeError, ValueError):
        return None
    caption_id = str(value.get("caption_id", value.get("block_id", value.get("id", fallback_id))))
    return CaptionCandidate(
        caption_id=caption_id,
        page_number=page_number,
        text=text,
        bbox=_as_bbox(value.get("bbox")),
        source=str(value.get("source", "semantic_block")),
    )


def _normalize_captions(
    captions: Sequence[Mapping[str, Any] | CaptionCandidate],
) -> list[CaptionCandidate]:
    normalized: list[CaptionCandidate] = []
    for index, caption in enumerate(captions, start=1):
        if isinstance(caption, CaptionCandidate):
            if _figure_number(caption.text) is not None:
                normalized.append(caption)
            continue
        candidate = _caption_from_mapping(caption, f"CAPTION-{index:04d}")
        if candidate is not None:
            normalized.append(candidate)
    return normalized


def _asset_id(asset: Mapping[str, Any], index: int) -> str:
    for key in ("asset_id", "image_id", "item_id", "id"):
        value = asset.get(key)
        if value:
            return str(value)
    return f"VISUAL-ASSET-{index:04d}"


def compute_perceptual_hash(path: Path, *, hash_size: int = 8) -> str:
    """Return a deterministic difference hash for a local raster asset."""

    if hash_size < 2:
        raise ValueError("Perceptual hash_size must be at least 2.")
    image_module: Any = importlib.import_module("PIL.Image")
    image_ops: Any = importlib.import_module("PIL.ImageOps")
    with image_module.open(path) as source_image:
        oriented = image_ops.exif_transpose(source_image)
        image = oriented.convert("L").resize(
            (hash_size + 1, hash_size),
            resample=image_module.Resampling.LANCZOS,
        )
        if hasattr(image, "get_flattened_data"):
            pixels = list(image.get_flattened_data())
        else:  # Pillow 11 compatibility; removed once the minimum reaches 12.
            pixels = list(image.getdata())
    bits = 0
    for row in range(hash_size):
        offset = row * (hash_size + 1)
        for column in range(hash_size):
            bits = (bits << 1) | int(pixels[offset + column] > pixels[offset + column + 1])
    width = (hash_size * hash_size + 3) // 4
    return f"{bits:0{width}x}"


def _explicit_caption_values(asset: Mapping[str, Any]) -> list[tuple[str, BBox | None]]:
    results: list[tuple[str, BBox | None]] = []
    caption_bbox = _as_bbox(asset.get("caption_bbox"))
    for field in _CAPTION_FIELDS:
        value = asset.get(field)
        if isinstance(value, str) and _figure_number(value) is not None:
            results.append((_normalized_text(value), caption_bbox))
    values = asset.get("captions")
    if isinstance(values, Sequence) and not isinstance(values, (str, bytes)):
        for value in values:
            if isinstance(value, str) and _figure_number(value) is not None:
                results.append((_normalized_text(value), caption_bbox))
            elif isinstance(value, Mapping):
                text = value.get("text")
                if isinstance(text, str) and _figure_number(text) is not None:
                    results.append((_normalized_text(text), _as_bbox(value.get("bbox"))))
    return results


def _placements_from_asset(
    asset: Mapping[str, Any], raw_index: int, asset_root: Path | None
) -> list[_Placement]:
    asset_id = _asset_id(asset, raw_index + 1)
    source = str(asset.get("source", asset.get("extractor", "unknown")))
    label = str(asset.get("label", asset.get("role", "picture"))).casefold()
    path_value = asset.get("path")
    path = str(path_value) if path_value is not None else None
    sha_value = asset.get("sha256", asset.get("image_hash"))
    perceptual_value = asset.get("perceptual_hash", asset.get("phash"))
    if not perceptual_value and path is not None and asset_root is not None:
        asset_path = Path(path)
        if not asset_path.is_absolute():
            asset_path = asset_root / asset_path
        with suppress(OSError, ValueError):
            perceptual_value = compute_perceptual_hash(asset_path)
    try:
        intrinsic_width = int(asset["width"]) if asset.get("width") is not None else None
        intrinsic_height = int(asset["height"]) if asset.get("height") is not None else None
    except (TypeError, ValueError):
        intrinsic_width = intrinsic_height = None

    risk_flags_value = asset.get("risk_flags", ())
    risk_flags = (
        tuple(sorted(str(value) for value in risk_flags_value))
        if isinstance(risk_flags_value, Sequence) and not isinstance(risk_flags_value, (str, bytes))
        else ()
    )
    raw_classifications = asset.get("picture_classifications", ())
    picture_classifications = (
        tuple(dict(value) for value in raw_classifications if isinstance(value, Mapping))
        if isinstance(raw_classifications, Sequence)
        and not isinstance(raw_classifications, (str, bytes))
        else ()
    )

    def optional_int(field: str) -> int | None:
        value = asset.get(field)
        if value is None:
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    page_boxes: list[tuple[int, BBox | None]] = []
    page_value = asset.get("page_number", asset.get("page"))
    if page_value is not None:
        with suppress(TypeError, ValueError):
            page_boxes.append((int(page_value), _as_bbox(asset.get("bbox"))))
    else:
        page_values = asset.get("page_numbers")
        boxes_by_page = asset.get("bboxes_by_page")
        if isinstance(page_values, Sequence) and not isinstance(page_values, (str, bytes)):
            for page_item in page_values:
                try:
                    page_number = int(page_item)
                except (TypeError, ValueError):
                    continue
                raw_boxes: Any = None
                if isinstance(boxes_by_page, Mapping):
                    raw_boxes = boxes_by_page.get(str(page_number), boxes_by_page.get(page_number))
                if isinstance(raw_boxes, Sequence) and not isinstance(raw_boxes, (str, bytes)):
                    valid_boxes = [_as_bbox(raw_box) for raw_box in raw_boxes]
                    page_boxes.extend((page_number, box) for box in valid_boxes if box is not None)
                if not any(page == page_number for page, _ in page_boxes):
                    page_boxes.append((page_number, None))

    placements: list[_Placement] = []
    explicit_values = _explicit_caption_values(asset)
    for placement_index, (page_number, bbox) in enumerate(page_boxes, start=1):
        explicit_captions = tuple(
            CaptionCandidate(
                caption_id=f"{asset_id}-EXPLICIT-CAPTION-{caption_index:02d}",
                page_number=page_number,
                text=text,
                bbox=caption_bbox,
                source=f"{source}_asset_metadata",
            )
            for caption_index, (text, caption_bbox) in enumerate(explicit_values, start=1)
        )
        placements.append(
            _Placement(
                asset_id=asset_id,
                placement_id=f"{asset_id}@P{page_number:04d}-{placement_index:02d}",
                raw_index=raw_index,
                source=source,
                label=label,
                page_number=page_number,
                bbox=bbox,
                path=path,
                sha256=str(sha_value) if sha_value else None,
                perceptual_hash=str(perceptual_value) if perceptual_value else None,
                intrinsic_width=intrinsic_width,
                intrinsic_height=intrinsic_height,
                explicit_captions=explicit_captions,
                risk_flags=risk_flags,
                drawing_count=optional_int("drawing_count"),
                primitive_count=optional_int("primitive_count"),
                text_line_overlap_count=optional_int("text_line_overlap_count"),
                picture_classifications=picture_classifications,
            )
        )
    return placements


def _area(bbox: BBox) -> float:
    return max(0.0, bbox[2] - bbox[0]) * max(0.0, bbox[3] - bbox[1])


def _intersection(left: BBox, right: BBox) -> float:
    width = max(0.0, min(left[2], right[2]) - max(left[0], right[0]))
    height = max(0.0, min(left[3], right[3]) - max(left[1], right[1]))
    return width * height


def _iou(left: BBox, right: BBox) -> float:
    intersection = _intersection(left, right)
    union = _area(left) + _area(right) - intersection
    return intersection / union if union > 0 else 0.0


def _containment_overlap(left: BBox, right: BBox) -> float:
    denominator = min(_area(left), _area(right))
    return _intersection(left, right) / denominator if denominator > 0 else 0.0


def _horizontal_overlap(left: BBox, right: BBox) -> float:
    overlap = max(0.0, min(left[2], right[2]) - max(left[0], right[0]))
    denominator = min(left[2] - left[0], right[2] - right[0])
    return overlap / denominator if denominator > 0 else 0.0


def _vertical_overlap(left: BBox, right: BBox) -> float:
    overlap = max(0.0, min(left[3], right[3]) - max(left[1], right[1]))
    denominator = min(left[3] - left[1], right[3] - right[1])
    return overlap / denominator if denominator > 0 else 0.0


def _is_logo_like(placement: _Placement, page_size: PageSize | None) -> bool:
    descriptor = f"{placement.label} {placement.path or ''}".casefold()
    if any(token in descriptor for token in ("logo", "icon", "stamp", "ornament")):
        return True
    if placement.bbox is not None:
        width = placement.bbox[2] - placement.bbox[0]
        height = placement.bbox[3] - placement.bbox[1]
        if min(width, height) <= 24 and _area(placement.bbox) <= 3000:
            return True
        if min(width, height) <= 48 and max(width, height) <= 250:
            # Publisher marks and institutional wordmarks are commonly emitted
            # by layout extractors as shallow "pictures" on the first page.
            return True
        if page_size is not None:
            page_area = max(page_size[0] * page_size[1], 1.0)
            if _area(placement.bbox) / page_area < 0.0025 and max(width, height) < 100:
                return True
    return (
        placement.intrinsic_width is not None
        and placement.intrinsic_height is not None
        and max(placement.intrinsic_width, placement.intrinsic_height) <= 96
    )


def _classification_furniture_reason(
    placement: _Placement,
    page_size: PageSize | None,
) -> str | None:
    """Use a negative classifier label only when geometry corroborates it."""

    if placement.bbox is None or page_size is None:
        return None
    predictions = [
        (
            str(value.get("classification_label", value.get("class_name", ""))).casefold(),
            float(value["confidence"]),
        )
        for value in placement.picture_classifications
        if isinstance(value.get("confidence"), int | float)
    ]
    negative = [
        (label, confidence)
        for label, confidence in predictions
        if label in {"logo", "icon", "signature", "stamp", "decorative", "decoration"}
        and confidence >= 0.90
    ]
    if not negative:
        return None
    page_width, page_height = page_size
    x0, y0, x1, y1 = placement.bbox
    area_ratio = _area(placement.bbox) / max(page_width * page_height, 1.0)
    near_edge = (
        x0 <= page_width * 0.08
        or y0 <= page_height * 0.10
        or x1 >= page_width * 0.92
        or y1 >= page_height * 0.90
    )
    compact = area_ratio <= 0.035
    shallow = min(x1 - x0, y1 - y0) <= max(48.0, min(page_width, page_height) * 0.08)
    if not (near_edge or compact or shallow):
        return None
    label, confidence = max(negative, key=lambda item: (item[1], item[0]))
    return f"picture_classification_{label}_{confidence:.3f}_with_geometry"


def _caption_similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, _caption_key(left), _caption_key(right), autojunk=False).ratio()


def _contained_accessory_match(
    placement: _Placement,
    placements: Sequence[_Placement],
    preliminary_matches: Mapping[str, tuple[_CaptionMatch | None, bool]],
    page_size: PageSize | None,
) -> _CaptionMatch | None:
    """Resolve a shallow legend/colorbar contained by a captioned visual.

    Embedded colorbars are often emitted as independent rasters and resemble
    logo-like strips by dimensions alone.  Containment inside a much larger,
    spatially captioned visual is strong evidence that the strip belongs to
    that figure.  External logos cannot pass the containment and shape gates.
    """

    if placement.bbox is None or page_size is None:
        return None
    descriptor = f"{placement.label} {placement.path or ''}".casefold()
    if any(token in descriptor for token in ("logo", "icon", "stamp", "ornament")):
        return None
    width = placement.bbox[2] - placement.bbox[0]
    height = placement.bbox[3] - placement.bbox[1]
    page_width, page_height = page_size
    shallow_accessory = (
        width / max(height, 0.001) >= 6.0
        and width >= page_width * 0.18
        and height <= max(18.0, page_height * 0.04)
    )
    if not shallow_accessory:
        return None

    candidates: list[tuple[float, _CaptionMatch]] = []
    for host in placements:
        if (
            host.placement_id == placement.placement_id
            or host.page_number != placement.page_number
            or host.bbox is None
            or host.label in {"table", "logo", "icon", "stamp", "decorative"}
            or _is_logo_like(host, page_size)
        ):
            continue
        host_match, host_ambiguous = preliminary_matches.get(host.placement_id, (None, False))
        if host_match is None or host_ambiguous or host_match.method == "asset_metadata":
            continue
        containment = _intersection(placement.bbox, host.bbox) / max(_area(placement.bbox), 1.0)
        if containment < 0.90 or _area(host.bbox) < _area(placement.bbox) * 6.0:
            continue
        if placement.explicit_captions and not any(
            _figure_number(explicit.text) == _figure_number(host_match.caption.text)
            and _caption_similarity(explicit.text, host_match.caption.text) >= 0.68
            for explicit in placement.explicit_captions
        ):
            continue
        candidates.append(
            (
                containment,
                _CaptionMatch(
                    caption=host_match.caption,
                    score=max(0.70, min(0.96, host_match.score - 0.02)),
                    method="contained_visual_accessory",
                ),
            )
        )
    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item[0], -item[1].score, item[1].caption.caption_id))
    return candidates[0][1]


def _association_score(
    placement: _Placement,
    caption: CaptionCandidate,
    page_size: PageSize | None,
) -> float | None:
    if (
        placement.page_number != caption.page_number
        or placement.bbox is None
        or caption.bbox is None
    ):
        return None
    if _is_logo_like(placement, page_size):
        return None
    image_bbox = placement.bbox
    caption_bbox = caption.bbox
    overlap = _horizontal_overlap(image_bbox, caption_bbox)
    if overlap < 0.20:
        return None

    page_height = (
        page_size[1] if page_size is not None else max(image_bbox[3], caption_bbox[3], 792.0)
    )
    max_gap = max(42.0, page_height * 0.115)
    gap = caption_bbox[1] - image_bbox[3]
    image_height = image_bbox[3] - image_bbox[1]
    # A Docling/PyMuPDF crop can include the caption at its lower edge.
    embedded_lower_caption = (
        _intersection(image_bbox, caption_bbox) > 0
        and caption_bbox[1] >= image_bbox[1] + image_height * 0.62
    )
    if not embedded_lower_caption and (gap < -8.0 or gap > max_gap):
        return None
    proximity = 1.0 if embedded_lower_caption else max(0.0, 1.0 - max(gap, 0.0) / max_gap)
    return min(0.98, 0.48 + 0.30 * overlap + 0.20 * proximity)


def _match_caption(
    placement: _Placement,
    page_captions: Sequence[CaptionCandidate],
    page_size: PageSize | None,
) -> tuple[_CaptionMatch | None, bool]:
    candidates: list[_CaptionMatch] = []
    for caption in page_captions:
        score = _association_score(placement, caption, page_size)
        if score is not None:
            candidates.append(_CaptionMatch(caption=caption, score=score, method="spatial"))

    for explicit in placement.explicit_captions:
        if _is_logo_like(placement, page_size):
            continue
        matching = [
            caption
            for caption in page_captions
            if _caption_similarity(explicit.text, caption.text) >= 0.86
        ]
        for caption in matching:
            score = _association_score(placement, caption, page_size)
            if score is not None:
                candidates.append(
                    _CaptionMatch(
                        caption=caption, score=min(0.99, score + 0.05), method="text_and_spatial"
                    )
                )
        if not matching and explicit.bbox is None:
            candidates.append(_CaptionMatch(caption=explicit, score=0.64, method="asset_metadata"))
        elif not matching:
            score = _association_score(placement, explicit, page_size)
            if score is not None:
                candidates.append(
                    _CaptionMatch(caption=explicit, score=score, method="asset_metadata_spatial")
                )

    candidates.sort(key=lambda item: (-item.score, item.caption.caption_id))
    if not candidates:
        return None, False
    ambiguous = (
        len(candidates) > 1
        and candidates[0].caption.caption_id != candidates[1].caption.caption_id
        and abs(candidates[0].score - candidates[1].score) < 0.04
    )
    return candidates[0], ambiguous


def _hash_distance(left: str, right: str) -> int | None:
    try:
        return (int(left, 16) ^ int(right, 16)).bit_count()
    except ValueError:
        return None


def _captions_compatible(left: _CaptionMatch | None, right: _CaptionMatch | None) -> bool:
    if left is None or right is None:
        return True
    left_number = _figure_number(left.caption.text)
    right_number = _figure_number(right.caption.text)
    if left_number and right_number and left_number != right_number:
        return False
    return _caption_similarity(left.caption.text, right.caption.text) >= 0.68


def _duplicate_pair(left: _Placement, right: _Placement) -> bool:
    if left.page_number != right.page_number or left.bbox is None or right.bbox is None:
        return False
    iou = _iou(left.bbox, right.bbox)
    containment = _containment_overlap(left.bbox, right.bbox)
    same_hash = bool(left.sha256 and right.sha256 and left.sha256 == right.sha256)
    similar_phash = False
    if left.perceptual_hash and right.perceptual_hash:
        distance = _hash_distance(left.perceptual_hash, right.perceptual_hash)
        similar_phash = distance is not None and distance <= 6
    if same_hash and (iou >= 0.18 or containment >= 0.70):
        return True
    if similar_phash and (iou >= 0.35 or containment >= 0.75):
        return True
    return (left.source != right.source and iou >= 0.52) or containment >= 0.88


def _panel_pair(
    left: _Placement,
    right: _Placement,
    match: _CaptionMatch,
    page_size: PageSize | None,
) -> bool:
    if left.bbox is None or right.bbox is None:
        return False
    if _iou(left.bbox, right.bbox) >= 0.40:
        return False
    union_x0 = min(left.bbox[0], right.bbox[0])
    union_x1 = max(left.bbox[2], right.bbox[2])
    horizontal_gap = max(0.0, max(left.bbox[0], right.bbox[0]) - min(left.bbox[2], right.bbox[2]))
    vertical_gap = max(0.0, max(left.bbox[1], right.bbox[1]) - min(left.bbox[3], right.bbox[3]))
    page_width = page_size[0] if page_size is not None else max(union_x1, 612.0)
    page_height = page_size[1] if page_size is not None else max(left.bbox[3], right.bbox[3], 792.0)
    horizontally_arranged = (
        horizontal_gap <= page_width * 0.12 and _vertical_overlap(left.bbox, right.bbox) >= 0.45
    )
    vertically_arranged = (
        vertical_gap <= page_height * 0.10 and _horizontal_overlap(left.bbox, right.bbox) >= 0.45
    )
    if not horizontally_arranged and not vertically_arranged:
        return False
    if match.caption.bbox is None:
        return True
    caption_bbox = match.caption.bbox
    union_bbox = (
        union_x0,
        min(left.bbox[1], right.bbox[1]),
        union_x1,
        max(left.bbox[3], right.bbox[3]),
    )
    if _horizontal_overlap(union_bbox, caption_bbox) < 0.25:
        return False
    union_height = union_bbox[3] - union_bbox[1]
    embedded_lower_caption = (
        _intersection(union_bbox, caption_bbox) > 0
        and caption_bbox[1] >= union_bbox[1] + union_height * 0.62
    )
    caption_gap = caption_bbox[1] - union_bbox[3]
    return embedded_lower_caption or -8.0 <= caption_gap <= max(42.0, page_height * 0.115)


def _union_bbox(values: Sequence[BBox]) -> BBox:
    return (
        min(value[0] for value in values),
        min(value[1] for value in values),
        max(value[2] for value in values),
        max(value[3] for value in values),
    )


def _unique_panel_count(placements: Sequence[_Placement]) -> int:
    panel_boxes: list[BBox] = []
    for placement in sorted(
        placements,
        key=lambda item: (
            item.bbox[1] if item.bbox else float("inf"),
            item.bbox[0] if item.bbox else float("inf"),
        ),
    ):
        if placement.bbox is None:
            continue
        if any(
            _iou(placement.bbox, existing) >= 0.50
            or _containment_overlap(placement.bbox, existing) >= 0.85
            for existing in panel_boxes
        ):
            continue
        panel_boxes.append(placement.bbox)
    return max(1, len(panel_boxes))


def _caption_panel_count(caption: str | None) -> int:
    """Infer panels represented inside one compound raster from its caption.

    Extractors commonly return a complete multi-panel scholarly figure as one
    raster.  Geometry can therefore report one placement even when the caption
    explicitly identifies left/centre/right subplots or labelled panels.  The
    caption signal is conservative: it is only considered when the caption
    itself contains ``panel`` or ``subplot`` terminology.
    """

    if not caption:
        return 1

    counts = [1]
    subfigure_labels: dict[str, set[str]] = {}
    for match in _SUBFIGURE_REFERENCE_RE.finditer(caption):
        subfigure_labels.setdefault(match.group("number"), set()).add(
            match.group("label").casefold()
        )
    counts.extend(len(labels) for labels in subfigure_labels.values() if len(labels) >= 2)

    if not _PANEL_TERM_RE.search(caption):
        return max(counts)

    for match in _PANEL_COUNT_RE.finditer(caption):
        token = match.group(1).casefold()
        with suppress(ValueError):
            counts.append(int(token))
        if token in _NUMBER_WORDS:
            counts.append(_NUMBER_WORDS[token])

    labels = {match.casefold() for match in _PANEL_LABEL_RE.findall(caption)}
    if len(labels) >= 2:
        counts.append(len(labels))

    direction_aliases = {
        "centre": "center",
        "middle": "center",
        "upper": "top",
        "lower": "bottom",
    }
    directions = {
        direction_aliases.get(match.casefold(), match.casefold())
        for match in _PANEL_DIRECTION_RE.findall(caption)
    }
    if len(directions) >= 2:
        counts.append(len(directions))

    # A plural term by itself is explicit evidence of at least two panels.
    if re.search(r"\b(?:panels|subplots)\b", caption, re.IGNORECASE):
        counts.append(2)
    return max(counts)


def _vector_furniture_reason(
    placement: _Placement,
    *,
    page_size: PageSize | None,
    first_page: int | None,
    last_page: int | None,
) -> str | None:
    """Return deterministic evidence that a raw vector is page furniture.

    The vector record remains available as evidence.  This helper only keeps
    high-confidence editorial/promotional furniture out of the canonical
    *scholarly figure* inventory.  A spatially resolved figure caption always
    takes precedence at the call site.
    """

    if placement.source != "pymupdf_vector_drawings" or placement.bbox is None:
        return None
    if "LIKELY_PAGE_FURNITURE" in placement.risk_flags:
        return "vector_detector_page_furniture"
    if page_size is None:
        return None
    page_width, page_height = page_size
    x0, y0, x1, y1 = placement.bbox
    width_ratio = (x1 - x0) / max(page_width, 1.0)
    height_ratio = (y1 - y0) / max(page_height, 1.0)
    top_ratio = y0 / max(page_height, 1.0)
    bottom_ratio = y1 / max(page_height, 1.0)
    if (
        placement.page_number == first_page
        and top_ratio <= 0.12
        and bottom_ratio <= 0.19
        and width_ratio >= 0.65
        and height_ratio <= 0.12
        and "PAGE_EDGE_PROXIMITY" in placement.risk_flags
    ):
        return "first_page_editorial_banner"
    average_primitives = (placement.primitive_count or 0) / max(placement.drawing_count or 0, 1)
    if (
        placement.page_number == last_page
        and top_ratio >= 0.65
        and bottom_ratio >= 0.88
        and (placement.text_line_overlap_count or 0) == 0
        and average_primitives >= 32.0
        and "PAGE_EDGE_PROXIMITY" in placement.risk_flags
    ):
        return "last_page_outlined_promotion"
    return None


def _issue(
    code: str,
    message: str,
    *,
    page_number: int,
    asset_ids: Sequence[str],
    evidence: Mapping[str, Any],
    remediation: str,
) -> dict[str, Any]:
    return {
        "severity": "warning",
        "code": code,
        "message": message,
        "page_number": page_number,
        "related_ids": sorted(set(asset_ids)),
        "evidence": dict(evidence),
        "suggested_remediation": remediation,
    }


def canonicalize_figures(
    raw_assets: Sequence[Mapping[str, Any]],
    captions: Sequence[Mapping[str, Any] | CaptionCandidate] = (),
    *,
    page_sizes: Mapping[int, PageSize | Mapping[str, Any] | Sequence[float]] | None = None,
    asset_root: Path | None = None,
) -> FigureCanonicalizationResult:
    """Reconcile extractor assets into deterministic canonical scholarly figures.

    Assets are grouped only within a physical page. Cross-extractor overlap,
    hashes and perceptual hashes resolve duplicates; disjoint assets can be
    grouped as panels only when they share a spatially valid figure caption.
    Small logos/icons/stamps are retained as unassigned raw assets and cannot
    inherit a nearby caption.
    """

    sizes = {
        int(page): parsed
        for page, value in (page_sizes or {}).items()
        if (parsed := _page_size(value)) is not None
    }
    first_page = min(sizes) if sizes else None
    last_page = max(sizes) if sizes else None
    normalized_captions = _normalize_captions(captions)
    captions_by_page: dict[int, list[CaptionCandidate]] = {}
    for caption in normalized_captions:
        captions_by_page.setdefault(caption.page_number, []).append(caption)

    placements = [
        placement
        for raw_index, raw_asset in enumerate(raw_assets)
        for placement in _placements_from_asset(raw_asset, raw_index, asset_root)
    ]
    issues: list[dict[str, Any]] = []
    unassigned: set[str] = set()
    eligible: list[_Placement] = []
    matches: dict[str, _CaptionMatch | None] = {}
    preliminary_matches = {
        placement.placement_id: _match_caption(
            placement,
            captions_by_page.get(placement.page_number, ()),
            sizes.get(placement.page_number),
        )
        for placement in placements
    }
    classification_furniture: dict[str, str] = {}
    for placement in placements:
        match, _ambiguous = preliminary_matches[placement.placement_id]
        reason = _classification_furniture_reason(
            placement,
            sizes.get(placement.page_number),
        )
        if reason is not None and match is None:
            classification_furniture[placement.placement_id] = reason
    # Classification belongs to the visual entity, not merely one extractor's
    # crop. Propagate a geometry-corroborated negative label only across a
    # deterministic same-page duplicate and never across a captioned asset.
    for classified in placements:
        if classified.placement_id not in classification_furniture:
            continue
        for duplicate in placements:
            duplicate_match, _ambiguous = preliminary_matches[duplicate.placement_id]
            if duplicate_match is not None or not _duplicate_pair(classified, duplicate):
                continue
            classification_furniture.setdefault(
                duplicate.placement_id,
                f"duplicate_of_{classified.placement_id}",
            )

    for placement in placements:
        page_size = sizes.get(placement.page_number)
        if placement.label in {"table", "logo", "icon", "stamp", "decorative"}:
            unassigned.add(placement.asset_id)
            continue
        match, ambiguous = preliminary_matches[placement.placement_id]
        furniture_reason = (
            _vector_furniture_reason(
                placement,
                page_size=page_size,
                first_page=first_page,
                last_page=last_page,
            )
            if match is None
            else None
        )
        if furniture_reason is not None:
            unassigned.add(placement.asset_id)
            continue
        classification_furniture_reason = classification_furniture.get(placement.placement_id)
        if classification_furniture_reason is not None and match is None:
            # The raw asset and classifier provenance remain in the evidence
            # and classification layers; this only withholds promotion to a
            # canonical scholarly figure.
            unassigned.add(placement.asset_id)
            continue
        if _is_logo_like(placement, page_size):
            accessory_match = _contained_accessory_match(
                placement,
                placements,
                preliminary_matches,
                page_size,
            )
            if accessory_match is not None:
                eligible.append(placement)
                matches[placement.placement_id] = accessory_match
                continue
            unassigned.add(placement.asset_id)
            if placement.explicit_captions or match is not None:
                issues.append(
                    _issue(
                        "FIGURE_CAPTION_ASSOCIATION_RISK",
                        f"Logo-like asset {placement.asset_id} was prevented from inheriting a figure caption.",
                        page_number=placement.page_number,
                        asset_ids=[placement.asset_id],
                        evidence={"bbox": placement.bbox, "path": placement.path},
                        remediation="Inspect the caption and asset overlay; explicitly classify the asset if it is a real panel.",
                    )
                )
            continue
        eligible.append(placement)
        matches[placement.placement_id] = match
        if ambiguous:
            issues.append(
                _issue(
                    "FIGURE_CAPTION_ASSOCIATION_RISK",
                    f"Asset {placement.asset_id} has multiple similarly plausible captions.",
                    page_number=placement.page_number,
                    asset_ids=[placement.asset_id],
                    evidence={"bbox": placement.bbox},
                    remediation="Inspect caption geometry and assign a canonical caption explicitly.",
                )
            )

    disjoint_set = _DisjointSet(len(eligible))
    for left_index, left in enumerate(eligible):
        for right_index in range(left_index + 1, len(eligible)):
            right = eligible[right_index]
            if left.page_number != right.page_number:
                continue
            left_match = matches.get(left.placement_id)
            right_match = matches.get(right.placement_id)
            if _duplicate_pair(left, right):
                if _captions_compatible(left_match, right_match):
                    disjoint_set.union(left_index, right_index)
                else:
                    issues.append(
                        _issue(
                            "FIGURE_DUPLICATE_RISK",
                            "Overlapping visual assets have conflicting figure captions and were not merged.",
                            page_number=left.page_number,
                            asset_ids=[left.asset_id, right.asset_id],
                            evidence={"left_bbox": left.bbox, "right_bbox": right.bbox},
                            remediation="Review extractor overlays and select the correct caption before canonicalization.",
                        )
                    )
                continue
            if (left_match is None) != (right_match is None):
                panel_match = left_match if left_match is not None else right_match
                assert panel_match is not None
                if _caption_panel_count(panel_match.caption.text) >= 2 and _panel_pair(
                    left, right, panel_match, sizes.get(left.page_number)
                ):
                    disjoint_set.union(left_index, right_index)
                continue
            if left_match is None or right_match is None:
                continue
            same_caption = (
                left_match.caption.caption_id == right_match.caption.caption_id
                or _caption_similarity(left_match.caption.text, right_match.caption.text) >= 0.92
            )
            same_number = _figure_number(left_match.caption.text) == _figure_number(
                right_match.caption.text
            )
            if (
                same_caption
                and same_number
                and _panel_pair(left, right, left_match, sizes.get(left.page_number))
            ):
                disjoint_set.union(left_index, right_index)

    groups: dict[int, list[_Placement]] = {}
    for index, placement in enumerate(eligible):
        groups.setdefault(disjoint_set.find(index), []).append(placement)

    sorted_groups = sorted(
        groups.values(),
        key=lambda group: (
            group[0].page_number,
            min(item.bbox[1] for item in group if item.bbox is not None)
            if any(item.bbox is not None for item in group)
            else float("inf"),
            min(item.bbox[0] for item in group if item.bbox is not None)
            if any(item.bbox is not None for item in group)
            else float("inf"),
            min(item.asset_id for item in group),
        ),
    )
    counters: dict[int, int] = {}
    canonical_figures: list[dict[str, Any]] = []
    for group in sorted_groups:
        page_number = group[0].page_number
        counters[page_number] = counters.get(page_number, 0) + 1
        figure_id = f"FIG-P{page_number:04d}-{counters[page_number]:03d}"
        group_matches = [
            match
            for placement in group
            if (match := matches.get(placement.placement_id)) is not None
        ]
        group_matches.sort(key=lambda item: (-item.score, item.caption.caption_id))
        best_match = group_matches[0] if group_matches else None
        boxes = [placement.bbox for placement in group if placement.bbox is not None]
        sources = sorted({placement.source for placement in group})
        placement_panel_count = _unique_panel_count(group)
        caption_panel_count = _caption_panel_count(
            best_match.caption.text if best_match is not None else None
        )
        panel_count = max(placement_panel_count, caption_panel_count)
        association_method = best_match.method if best_match else None
        if best_match is not None and panel_count > 1 and len(group_matches) < len(group):
            association_method = "spatial_multipanel_group"
        elif any(match.method == "contained_visual_accessory" for match in group_matches):
            association_method = "spatial_with_contained_accessory"
        confidence = 0.46
        if best_match is not None:
            confidence += best_match.score * 0.34
        if len(sources) > 1:
            confidence += 0.10
        if len(group) > placement_panel_count:
            confidence += 0.06
        confidence = min(0.99, confidence)

        asset_rows = []
        for placement in sorted(
            group, key=lambda item: (item.source, item.asset_id, item.placement_id)
        ):
            asset_row = {
                "asset_id": placement.asset_id,
                "placement_id": placement.placement_id,
                "source": placement.source,
                "page_number": placement.page_number,
                "bbox": list(placement.bbox) if placement.bbox else None,
                "path": placement.path,
                "sha256": placement.sha256,
                "perceptual_hash": placement.perceptual_hash,
            }
            if placement.picture_classifications:
                asset_row["picture_classifications"] = list(placement.picture_classifications)
            asset_rows.append(asset_row)
        figure_row = {
            "canonical_figure_id": figure_id,
            "page_number": page_number,
            "figure_number": _figure_number(best_match.caption.text) if best_match else None,
            "caption": best_match.caption.text if best_match else None,
            "caption_id": best_match.caption.caption_id if best_match else None,
            "caption_bbox": list(best_match.caption.bbox)
            if best_match and best_match.caption.bbox
            else None,
            "caption_association_method": association_method,
            "bbox": list(_union_bbox(boxes)) if boxes else None,
            "asset_ids": sorted({placement.asset_id for placement in group}),
            "source_extractors": sources,
            "assets": asset_rows,
            "panel_count": panel_count,
            "is_multi_panel": panel_count > 1,
            "confidence": round(confidence, 4),
        }
        figure_classifications = [
            classification
            for placement in sorted(
                group,
                key=lambda item: (item.source, item.asset_id, item.placement_id),
            )
            for classification in placement.picture_classifications
        ]
        if figure_classifications:
            figure_row["picture_classifications"] = figure_classifications
        canonical_figures.append(figure_row)
        if best_match is None:
            issues.append(
                _issue(
                    "FIGURE_CAPTION_ASSOCIATION_RISK",
                    f"Canonical figure {figure_id} has no spatially resolved caption.",
                    page_number=page_number,
                    asset_ids=[placement.asset_id for placement in group],
                    evidence={"figure_bbox": list(_union_bbox(boxes)) if boxes else None},
                    remediation="Inspect the page overlay and link a nearby figure-caption block if present.",
                )
            )

    represented_ids = {asset_id for figure in canonical_figures for asset_id in figure["asset_ids"]}
    all_ids = {_asset_id(asset, index + 1) for index, asset in enumerate(raw_assets)}
    unassigned.update(all_ids - represented_ids)
    issues.sort(
        key=lambda item: (
            int(item.get("page_number", 0)),
            str(item.get("code", "")),
            tuple(item.get("related_ids", [])),
        )
    )
    return FigureCanonicalizationResult(
        raw_visual_asset_count=len(raw_assets),
        canonical_figures=tuple(canonical_figures),
        unassigned_asset_ids=tuple(sorted(unassigned)),
        issues=tuple(issues),
    )
