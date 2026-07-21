from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from itertools import combinations
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

import pymupdf
from PIL import Image, ImageFilter, ImageOps

from legiverted.models import (
    BoundingBox,
    EmbeddedImageRecord,
    OCRConfig,
    OCRRegionRecord,
    OCRWordRecord,
    PageRecord,
)
from legiverted.utils import atomic_write_json, relative_posix, sha256_file


@dataclass
class _RasterPlacement:
    page_number: int
    bbox: BoundingBox
    pixel_area: int
    source_asset_ids: list[str] = field(default_factory=list)
    source_asset_sha256: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class _OCRAttempt:
    psm: int
    text: str
    word_boxes: list[dict[str, int | float | str]]
    confidence_statistics: dict[str, int | float | None]
    exit_code: int | None = None
    error: str | None = None

    @property
    def quality_confidence(self) -> float | None:
        value = self.confidence_statistics.get("quality_confidence")
        return float(value) if isinstance(value, (int, float)) else None


@dataclass(frozen=True)
class _VerticalSeparator:
    x0: int
    x1: int
    center: int
    projection_ratio: float


@dataclass(frozen=True)
class _PanelSegment:
    x0: int
    x1: int


def _intersection_area(left: BoundingBox, right: BoundingBox) -> float:
    width = max(0.0, min(left.x1, right.x1) - max(left.x0, right.x0))
    height = max(0.0, min(left.y1, right.y1) - max(left.y0, right.y0))
    return width * height


def _bbox_area(value: BoundingBox) -> float:
    return max(0.0, value.x1 - value.x0) * max(0.0, value.y1 - value.y0)


def _near_duplicate_bbox(left: BoundingBox, right: BoundingBox) -> bool:
    """Return true only when two placements cover essentially the same region."""

    left_area = _bbox_area(left)
    right_area = _bbox_area(right)
    if left_area <= 0 or right_area <= 0:
        return False
    intersection = _intersection_area(left, right)
    return intersection / max(left_area, right_area) >= 0.92


def _merge_bbox(left: BoundingBox, right: BoundingBox) -> BoundingBox:
    return BoundingBox(
        x0=min(left.x0, right.x0),
        y0=min(left.y0, right.y0),
        x1=max(left.x1, right.x1),
        y1=max(left.y1, right.y1),
    )


def _deduplicate_placements(images: list[EmbeddedImageRecord]) -> list[_RasterPlacement]:
    """Collapse extractor duplicates while retaining every source asset identifier."""

    raw: list[_RasterPlacement] = []
    for image in images:
        pixel_area = image.width * image.height
        for page_key, boxes in image.bboxes_by_page.items():
            for box in boxes:
                raw.append(
                    _RasterPlacement(
                        page_number=int(page_key),
                        bbox=BoundingBox(x0=box[0], y0=box[1], x1=box[2], y1=box[3]),
                        pixel_area=pixel_area,
                        source_asset_ids=[image.image_id],
                        source_asset_sha256={image.image_id: image.sha256},
                    )
                )
    raw.sort(
        key=lambda item: (
            item.page_number,
            item.bbox.y0,
            item.bbox.x0,
            item.bbox.y1,
            item.bbox.x1,
            item.source_asset_ids[0],
        )
    )
    merged: list[_RasterPlacement] = []
    for placement in raw:
        duplicate = next(
            (
                candidate
                for candidate in merged
                if candidate.page_number == placement.page_number
                and _near_duplicate_bbox(candidate.bbox, placement.bbox)
            ),
            None,
        )
        if duplicate is None:
            merged.append(placement)
            continue
        duplicate.bbox = _merge_bbox(duplicate.bbox, placement.bbox)
        duplicate.pixel_area = max(duplicate.pixel_area, placement.pixel_area)
        duplicate.source_asset_ids = sorted(
            {*duplicate.source_asset_ids, *placement.source_asset_ids}
        )
        duplicate.source_asset_sha256.update(placement.source_asset_sha256)
    return merged


def _normalized_similarity(left: str, right: str) -> float:
    def clean(value: str) -> str:
        return re.sub(r"\W+", " ", value.casefold()).strip()

    clean_left, clean_right = clean(left), clean(right)
    if not clean_left or not clean_right:
        return 0.0
    return SequenceMatcher(None, clean_left, clean_right, autojunk=False).ratio()


def _ocr_text_consensus(left: str, right: str) -> float:
    left_tokens = re.findall(r"\w+", left.casefold(), flags=re.UNICODE)
    right_tokens = re.findall(r"\w+", right.casefold(), flags=re.UNICODE)
    if not left_tokens or not right_tokens:
        return 0.0
    left_counts, right_counts = Counter(left_tokens), Counter(right_tokens)
    overlap = sum(min(count, right_counts[token]) for token, count in left_counts.items())
    token_f1 = 2 * overlap / (len(left_tokens) + len(right_tokens))
    sequence = SequenceMatcher(
        None,
        " ".join(left_tokens),
        " ".join(right_tokens),
        autojunk=False,
    ).ratio()
    # OCR segmentation modes can agree on words while ordering chart labels
    # differently. Token agreement therefore carries more weight than order.
    return 0.70 * token_f1 + 0.30 * sequence


def _native_duplicate_metrics(ocr_text: str, native_text: str) -> tuple[bool, dict[str, object]]:
    """Conservatively identify OCR that adds no tokens beyond native evidence."""

    def tokens(value: str) -> list[str]:
        return re.findall(r"\w+", value.casefold(), flags=re.UNICODE)

    ocr_tokens = tokens(ocr_text)
    native_tokens = tokens(native_text)
    if not ocr_tokens or not native_tokens:
        return False, {
            "sequence_similarity": _normalized_similarity(ocr_text, native_text),
            "ocr_token_coverage": 0.0,
            "unmatched_ocr_tokens": len(ocr_tokens),
        }
    ocr_counts = Counter(ocr_tokens)
    native_counts = Counter(native_tokens)
    matched = sum(min(count, native_counts[token]) for token, count in ocr_counts.items())
    coverage = matched / len(ocr_tokens)
    unmatched = len(ocr_tokens) - matched
    sequence_similarity = _normalized_similarity(ocr_text, native_text)
    # Do not suppress OCR that contributes even one additional lexical token:
    # a short qualifier such as "not" can materially change a quotation.
    duplicate = unmatched == 0 and (coverage == 1.0 or sequence_similarity >= 0.97)
    return duplicate, {
        "sequence_similarity": sequence_similarity,
        "ocr_token_coverage": coverage,
        "matched_ocr_tokens": matched,
        "unmatched_ocr_tokens": unmatched,
        "ocr_token_count": len(ocr_tokens),
        "native_token_count": len(native_tokens),
    }


def _ocr_confidence_statistics(
    word_boxes: list[dict[str, int | float | str]],
    minimum_confidence: float,
) -> dict[str, int | float | None]:
    """Compute a coverage-sensitive confidence for semantic OCR use."""

    observations: list[tuple[float, int]] = []
    for word in word_boxes:
        text = str(word.get("text") or "")
        raw_confidence = word.get("confidence")
        if not isinstance(raw_confidence, (int, float)) or raw_confidence < 0 or not text:
            continue
        weight = max(1, sum(character.isalnum() for character in text))
        observations.append((float(raw_confidence), weight))
    if not observations:
        return {
            "word_count": 0,
            "raw_mean_confidence": None,
            "median_confidence": None,
            "character_weighted_confidence": None,
            "high_confidence_word_ratio": 0.0,
            "quality_confidence": None,
        }
    confidences = [confidence for confidence, _weight in observations]
    total_weight = sum(weight for _confidence, weight in observations)
    weighted = sum(confidence * weight for confidence, weight in observations) / total_weight
    high_ratio = sum(1 for confidence in confidences if confidence >= minimum_confidence) / len(
        confidences
    )
    # Penalize otherwise-good means when much of the region is uncertain. This
    # keeps charts or screenshots with a few crisp labels from being certified.
    quality = weighted * (0.65 + 0.35 * high_ratio)
    return {
        "word_count": len(observations),
        "raw_mean_confidence": sum(confidences) / len(confidences),
        "median_confidence": median(confidences),
        "character_weighted_confidence": weighted,
        "high_confidence_word_ratio": high_ratio,
        "quality_confidence": quality,
    }


def _tesseract_version(executable: str) -> str | None:
    try:
        result = subprocess.run(
            [executable, "--version"],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    first_line = (result.stdout or result.stderr).splitlines()
    return first_line[0].strip() if first_line else None


def _tesseract_psm_candidates(image_path: Path, configured_psm: int) -> list[int]:
    try:
        with Image.open(image_path) as image:
            aspect_ratio = image.width / max(1, image.height)
    except OSError:
        aspect_ratio = 1.0
    if aspect_ratio >= 1.8:
        fallbacks = [3, 11, 4]
    elif aspect_ratio <= 0.8:
        fallbacks = [4, 11, 3]
    else:
        fallbacks = [3, 4, 11]
    return list(dict.fromkeys([configured_psm, *fallbacks]))


def _run_tesseract_attempt(
    executable: str,
    image_path: Path,
    config: OCRConfig,
    psm: int,
) -> _OCRAttempt:
    command = [
        executable,
        str(image_path),
        "stdout",
        "-l",
        "+".join(config.languages),
        "--psm",
        str(psm),
        "tsv",
    ]
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return _OCRAttempt(
            psm=psm,
            text="",
            word_boxes=[],
            confidence_statistics=_ocr_confidence_statistics([], config.raster_min_confidence),
            error=str(exc),
        )
    if result.returncode != 0:
        return _OCRAttempt(
            psm=psm,
            text="",
            word_boxes=[],
            confidence_statistics=_ocr_confidence_statistics([], config.raster_min_confidence),
            exit_code=result.returncode,
            error=result.stderr.strip()[-500:],
        )
    words, _confidences, word_boxes = _parse_tesseract_tsv_detailed(result.stdout)
    return _OCRAttempt(
        psm=psm,
        text=" ".join(words),
        word_boxes=word_boxes,
        confidence_statistics=_ocr_confidence_statistics(word_boxes, config.raster_min_confidence),
        exit_code=result.returncode,
    )


def _alphanumeric_count(value: str) -> int:
    return sum(character.isalnum() for character in value)


def _strong_single_attempt(attempt: _OCRAttempt, minimum_confidence: float) -> bool:
    confidence = attempt.quality_confidence
    high_ratio = attempt.confidence_statistics.get("high_confidence_word_ratio")
    word_count = attempt.confidence_statistics.get("word_count")
    return bool(
        attempt.text.strip()
        and confidence is not None
        and confidence >= minimum_confidence + 5.0
        and isinstance(high_ratio, (int, float))
        and high_ratio >= 0.80
        and isinstance(word_count, int)
        and word_count >= 4
        and _alphanumeric_count(attempt.text) >= 16
    )


def _qualified_for_consensus(attempt: _OCRAttempt, minimum_confidence: float) -> bool:
    high_ratio = attempt.confidence_statistics.get("high_confidence_word_ratio")
    return bool(
        (attempt.quality_confidence or 0.0) >= minimum_confidence
        and isinstance(high_ratio, (int, float))
        and high_ratio >= 0.55
    )


def _attempt_summary(attempt: _OCRAttempt) -> dict[str, object]:
    return {
        "psm": attempt.psm,
        "text": attempt.text,
        "text_sha256": hashlib.sha256(attempt.text.encode("utf-8")).hexdigest(),
        "alphanumeric_characters": _alphanumeric_count(attempt.text),
        "confidence_statistics": attempt.confidence_statistics,
        "exit_code": attempt.exit_code,
        "error": attempt.error,
    }


def _select_ocr_attempt(
    attempts: list[_OCRAttempt],
    minimum_confidence: float,
) -> tuple[_OCRAttempt, float | None, dict[str, object]]:
    if not attempts:
        empty = _OCRAttempt(
            psm=6,
            text="",
            word_boxes=[],
            confidence_statistics=_ocr_confidence_statistics([], minimum_confidence),
        )
        return (
            empty,
            None,
            {
                "reliable": False,
                "reason": "no_attempts",
                "consensus_score": 0.0,
                "coverage_ratio": 0.0,
                "selection_score": 0.0,
            },
        )
    nonempty = [attempt for attempt in attempts if attempt.text.strip()]
    if not nonempty:
        return (
            attempts[0],
            None,
            {
                "reliable": False,
                "reason": "no_text_in_any_attempt",
                "consensus_score": 0.0,
                "coverage_ratio": 0.0,
                "selection_score": 0.0,
            },
        )
    qualified = [
        attempt for attempt in nonempty if _qualified_for_consensus(attempt, minimum_confidence)
    ]
    coverage_reference = qualified or nonempty
    maximum_characters = max(_alphanumeric_count(attempt.text) for attempt in coverage_reference)
    ranked: list[tuple[bool, float, int, _OCRAttempt, float, float]] = []
    for index, attempt in enumerate(nonempty):
        others = [candidate for candidate in qualified if candidate is not attempt]
        consensus = (
            max(_ocr_text_consensus(attempt.text, candidate.text) for candidate in others)
            if others
            else 1.0
            if len(nonempty) == 1
            else 0.0
        )
        coverage = min(1.0, _alphanumeric_count(attempt.text) / max(1, maximum_characters))
        confidence = attempt.quality_confidence or 0.0
        high_ratio = attempt.confidence_statistics.get("high_confidence_word_ratio")
        enough_confident_words = isinstance(high_ratio, (int, float)) and high_ratio >= 0.55
        if len(nonempty) == 1:
            reliable = _strong_single_attempt(attempt, minimum_confidence)
        else:
            reliable = bool(
                confidence >= minimum_confidence
                and coverage >= 0.55
                and consensus >= 0.58
                and enough_confident_words
            )
        selection_score = 0.55 * confidence + 25.0 * consensus + 20.0 * coverage
        ranked.append((reliable, selection_score, -index, attempt, consensus, coverage))
    reliable, score, _negative_index, selected, consensus, coverage = max(ranked)
    selected_confidence = selected.quality_confidence
    if not reliable and selected_confidence is not None:
        selected_confidence = min(selected_confidence, minimum_confidence - 0.01)
    return (
        selected,
        selected_confidence,
        {
            "reliable": reliable,
            "reason": (
                "coverage_and_text_consensus"
                if reliable and len(nonempty) > 1
                else "configured_attempt_high_coverage"
                if reliable
                else "insufficient_coverage_or_consensus"
            ),
            "consensus_score": consensus,
            "coverage_ratio": coverage,
            "selection_score": score,
        },
    )


def _run_ocr_attempt_set(
    executable: str,
    image_path: Path,
    config: OCRConfig,
) -> tuple[list[_OCRAttempt], _OCRAttempt, float | None, dict[str, object]]:
    candidates = _tesseract_psm_candidates(image_path, config.raster_psm)
    attempts = [_run_tesseract_attempt(executable, image_path, config, candidates[0])]
    if not _strong_single_attempt(attempts[0], config.raster_min_confidence):
        attempts.extend(
            _run_tesseract_attempt(executable, image_path, config, psm) for psm in candidates[1:]
        )
    selected, confidence, selection = _select_ocr_attempt(attempts, config.raster_min_confidence)
    selection["selected_psm"] = selected.psm
    selection["attempted_psms"] = [attempt.psm for attempt in attempts]
    return attempts, selected, confidence, selection


def _detect_vertical_panel_segments(
    image_path: Path,
) -> tuple[list[_PanelSegment], dict[str, object]]:
    """Detect three- or four-panel infographics using long vertical separators."""

    diagnostics: dict[str, object] = {
        "attempted": True,
        "method": "dark_pixel_vertical_projection",
        "dark_pixel_threshold": 112,
        "minimum_projection_ratio": 0.35,
    }
    try:
        with Image.open(image_path) as source:
            grayscale = ImageOps.grayscale(source)
            width, height = grayscale.size
            pixels = grayscale.tobytes()
    except OSError as exc:
        diagnostics["reason"] = f"image_open_failed:{type(exc).__name__}"
        return [], diagnostics
    diagnostics["image_pixels"] = [width, height]
    if width < 300 or height < 150:
        diagnostics["reason"] = "image_too_small_for_panel_segmentation"
        return [], diagnostics

    projection = [0] * width
    for offset, pixel in enumerate(pixels):
        if pixel < 112:
            projection[offset % width] += 1
    minimum_dark_pixels = round(height * 0.35)
    internal_min = round(width * 0.10)
    internal_max = round(width * 0.90)
    qualifying = [
        x
        for x, count in enumerate(projection)
        if internal_min <= x <= internal_max and count >= minimum_dark_pixels
    ]
    groups: list[list[int]] = []
    maximum_gap = max(2, round(width * 0.0015))
    for x in qualifying:
        if not groups or x - groups[-1][-1] > maximum_gap:
            groups.append([x])
        else:
            groups[-1].append(x)

    maximum_rule_width = max(4, round(width * 0.015))
    separators: list[_VerticalSeparator] = []
    for group in groups:
        x0, x1 = group[0], group[-1]
        if x1 - x0 + 1 > maximum_rule_width:
            continue
        center = max(group, key=lambda x: (projection[x], -abs(x - (x0 + x1) / 2)))
        separators.append(
            _VerticalSeparator(
                x0=x0,
                x1=x1,
                center=center,
                projection_ratio=projection[center] / height,
            )
        )
    diagnostics["separator_candidates"] = [
        {
            "x0": separator.x0,
            "x1": separator.x1,
            "center": separator.center,
            "projection_ratio": separator.projection_ratio,
        }
        for separator in separators
    ]
    # One long rule is commonly an axis or box edge. Requiring two keeps this
    # fallback specific to clearly panelled infographics and avoids overreach.
    if len(separators) < 2:
        diagnostics["reason"] = "fewer_than_two_long_vertical_separators"
        return [], diagnostics

    padding = max(2, round(width * 0.0015))
    valid_layouts: list[
        tuple[int, float, float, tuple[_VerticalSeparator, ...], list[_PanelSegment]]
    ] = []
    for count in range(2, min(3, len(separators)) + 1):
        for selected in combinations(separators, count):
            ordered = tuple(sorted(selected, key=lambda item: item.center))
            starts = [0, *[item.x1 + 1 + padding for item in ordered]]
            ends = [*[item.x0 - padding for item in ordered], width]
            segments = [
                _PanelSegment(x0=start, x1=end) for start, end in zip(starts, ends, strict=True)
            ]
            widths = [segment.x1 - segment.x0 for segment in segments]
            if any(segment_width < width * 0.14 for segment_width in widths):
                continue
            if any(segment_width > width * 0.72 for segment_width in widths):
                continue
            valid_layouts.append(
                (
                    count,
                    sum(item.projection_ratio for item in ordered),
                    min(widths) / width,
                    ordered,
                    segments,
                )
            )
    if not valid_layouts:
        diagnostics["reason"] = "separator_layout_failed_width_constraints"
        return [], diagnostics
    _count, _projection_sum, _minimum_width, selected, segments = max(
        valid_layouts,
        key=lambda item: (
            item[0],
            item[1],
            item[2],
            tuple(separator.center for separator in item[3]),
        ),
    )
    diagnostics["selected_separators"] = [
        {
            "x0": separator.x0,
            "x1": separator.x1,
            "center": separator.center,
            "projection_ratio": separator.projection_ratio,
        }
        for separator in selected
    ]
    diagnostics["segments"] = [
        {
            "bbox_pixels": [segment.x0, 0, segment.x1, height],
            "normalized_bbox": [segment.x0 / width, 0.0, segment.x1 / width, 1.0],
        }
        for segment in segments
    ]
    diagnostics["separator_confidence"] = min(separator.projection_ratio for separator in selected)
    diagnostics["reason"] = "panel_layout_detected"
    return segments, diagnostics


def _offset_word_boxes(
    word_boxes: list[dict[str, int | float | str]],
    x_offset: int,
) -> list[dict[str, int | float | str]]:
    adjusted: list[dict[str, int | float | str]] = []
    for source in word_boxes:
        item = dict(source)
        left = item.get("left")
        if isinstance(left, (int, float)):
            item["left"] = left + x_offset
        adjusted.append(item)
    return adjusted


def _try_segmented_panel_ocr(
    executable: str,
    image_path: Path,
    config: OCRConfig,
    whole_selected: _OCRAttempt,
) -> tuple[str, float | None, list[dict[str, int | float | str]], dict[str, object]]:
    segments, diagnostics = _detect_vertical_panel_segments(image_path)
    diagnostics["accepted"] = False
    if not segments:
        return "", None, [], diagnostics

    segment_results: list[dict[str, object]] = []
    combined_text: list[str] = []
    combined_word_boxes: list[dict[str, int | float | str]] = []
    confidences: list[float] = []
    try:
        source_context = Image.open(image_path)
    except OSError as exc:
        diagnostics["reason"] = f"segment_source_open_failed:{type(exc).__name__}"
        return "", None, [], diagnostics
    with (
        source_context as source,
        TemporaryDirectory(prefix="legiverted-ocr-panels-") as temporary_directory,
    ):
        temporary_root = Path(temporary_directory)
        for index, segment in enumerate(segments, start=1):
            segment_path = temporary_root / f"segment-{index:03d}.png"
            source.crop((segment.x0, 0, segment.x1, source.height)).save(
                segment_path, format="PNG", optimize=False
            )
            attempts, selected, confidence, selection = _run_ocr_attempt_set(
                executable, segment_path, config
            )
            characters = _alphanumeric_count(selected.text)
            reliable = bool(
                selection.get("reliable")
                and confidence is not None
                and confidence >= config.raster_min_confidence
                and characters >= 12
            )
            segment_results.append(
                {
                    "segment_index": index,
                    "bbox_pixels": [segment.x0, 0, segment.x1, source.height],
                    "selected_psm": selected.psm,
                    "confidence": confidence,
                    "alphanumeric_characters": characters,
                    "reliable": reliable,
                    "selection": selection,
                    "attempts": [_attempt_summary(attempt) for attempt in attempts],
                }
            )
            if not reliable:
                continue
            assert confidence is not None
            combined_text.append(selected.text)
            combined_word_boxes.extend(_offset_word_boxes(selected.word_boxes, segment.x0))
            confidences.append(confidence)

    diagnostics["segment_results"] = segment_results
    if len(combined_text) != len(segments) or not confidences:
        diagnostics["reason"] = "one_or_more_panel_segments_unreliable"
        return "", None, [], diagnostics
    text = "\n".join(combined_text)
    characters = _alphanumeric_count(text)
    required_characters = max(36, round(_alphanumeric_count(whole_selected.text) * 0.55))
    diagnostics["combined_alphanumeric_characters"] = characters
    diagnostics["minimum_required_alphanumeric_characters"] = required_characters
    if characters < required_characters:
        diagnostics["reason"] = "segmented_text_coverage_below_whole_attempt"
        return "", None, [], diagnostics
    diagnostics["accepted"] = True
    diagnostics["reason"] = "all_panel_segments_reliable"
    diagnostics["combined_confidence"] = min(confidences)
    return text, min(confidences), combined_word_boxes, diagnostics


def _run_region_ocr(
    image_path: Path, config: OCRConfig
) -> tuple[str, float | None, str | None, dict[str, object]]:
    executable = shutil.which("tesseract")
    parameters: dict[str, object] = {
        "psm": config.raster_psm,
        "configured_psm": config.raster_psm,
        "languages": list(config.languages),
        "format": "tsv",
        "attempts": [],
    }
    if executable is None:
        parameters["selection"] = {"reliable": False, "reason": "engine_unavailable"}
        return "", None, None, parameters

    attempts, selected, confidence, selection = _run_ocr_attempt_set(executable, image_path, config)
    parameters["psm"] = selected.psm
    parameters["attempts"] = [_attempt_summary(attempt) for attempt in attempts]
    parameters["selection"] = selection
    parameters["word_boxes"] = selected.word_boxes
    parameters["confidence_statistics"] = selected.confidence_statistics
    text = selected.text
    if not selection.get("reliable"):
        segmented_text, segmented_confidence, segmented_boxes, segmentation = (
            _try_segmented_panel_ocr(executable, image_path, config, selected)
        )
        parameters["segmentation"] = segmentation
        if segmentation.get("accepted"):
            text = segmented_text
            confidence = segmented_confidence
            parameters["word_boxes"] = segmented_boxes
            combined_statistics = _ocr_confidence_statistics(
                segmented_boxes, config.raster_min_confidence
            )
            combined_statistics["quality_confidence"] = segmented_confidence
            parameters["confidence_statistics"] = combined_statistics
            raw_segment_results = segmentation.get("segment_results")
            segment_results = (
                [result for result in raw_segment_results if isinstance(result, dict)]
                if isinstance(raw_segment_results, list)
                else []
            )
            segment_consensus = [
                float(raw_selection.get("consensus_score") or 0.0)
                for result in segment_results
                if isinstance((raw_selection := result.get("selection")), dict)
            ]
            selection = {
                "reliable": True,
                "reason": "vertical_panel_segmentation_consensus",
                "strategy": "vertical_panel_segmentation",
                "selected_psm": None,
                "selected_psms": [result.get("selected_psm") for result in segment_results],
                "attempted_psms": [attempt.psm for attempt in attempts],
                "consensus_score": min(segment_consensus, default=0.0),
                "coverage_ratio": 1.0,
                "selection_score": segmented_confidence or 0.0,
            }
            parameters["selection"] = selection
    return text, confidence, _tesseract_version(executable), parameters


def _parse_tesseract_tsv(value: str) -> tuple[list[str], list[float]]:
    """Parse Tesseract TSV literally so quotes in OCR text cannot join rows."""

    words, confidences, _boxes = _parse_tesseract_tsv_detailed(value)
    return words, confidences


def _parse_tesseract_tsv_detailed(
    value: str,
) -> tuple[list[str], list[float], list[dict[str, int | float | str]]]:
    words: list[str] = []
    confidences: list[float] = []
    boxes: list[dict[str, int | float | str]] = []
    for line in value.splitlines()[1:]:
        columns = line.split("\t", 11)
        if len(columns) != 12 or columns[0] != "5":
            continue
        text = columns[11].strip()
        try:
            confidence = float(columns[10])
        except ValueError:
            confidence = -1.0
        if text:
            words.append(text)
            with suppress(ValueError):
                boxes.append(
                    {
                        "text": text,
                        "confidence": confidence if confidence >= 0 else -1.0,
                        "left": int(columns[6]),
                        "top": int(columns[7]),
                        "width": int(columns[8]),
                        "height": int(columns[9]),
                    }
                )
            if confidence >= 0:
                confidences.append(confidence)
    return words, confidences, boxes


def _preprocess_image(image_path: Path, config: OCRConfig) -> tuple[Path, dict[str, object]]:
    parameters: dict[str, object] = {
        "enabled": config.preprocess,
        "scale": config.preprocess_scale,
        "autocontrast": config.preprocess_autocontrast,
        "sharpen": config.preprocess_sharpen,
    }
    if not config.preprocess:
        return image_path, parameters
    target = image_path.with_name(image_path.stem + "-preprocessed.png")
    with Image.open(image_path) as source:
        processed = source.convert("L")
        if config.preprocess_autocontrast:
            processed = ImageOps.autocontrast(processed)
        if config.preprocess_scale != 1.0:
            size = (
                max(1, round(processed.width * config.preprocess_scale)),
                max(1, round(processed.height * config.preprocess_scale)),
            )
            processed = processed.resize(size, Image.Resampling.LANCZOS)
        if config.preprocess_sharpen:
            processed = processed.filter(ImageFilter.SHARPEN)
        processed.save(target, format="PNG", optimize=False)
        parameters["output_pixels"] = [processed.width, processed.height]
    return target, parameters


def _ocr_cache_key(
    image_sha256: str,
    config: OCRConfig,
    engine_version: str | None,
    preprocessing: dict[str, object],
) -> str:
    payload = {
        "cache_version": 4,
        "image_sha256": image_sha256,
        "engine": "tesseract",
        "engine_version": engine_version,
        "languages": config.languages,
        "psm": config.raster_psm,
        "preprocessing": preprocessing,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def detect_and_ocr_raster_regions(
    source_pdf: Path,
    pages: list[PageRecord],
    images: list[EmbeddedImageRecord],
    output_dir: Path,
    output_root: Path,
    config: OCRConfig,
    *,
    cache_dir: Path | None = None,
) -> list[OCRRegionRecord]:
    """Detect text-bearing raster risk without modifying native evidence text."""

    if not config.raster_regions:
        return []
    placements = _deduplicate_placements(images)

    output_dir.mkdir(parents=True, exist_ok=True)
    records: list[OCRRegionRecord] = []
    with pymupdf.open(source_pdf) as document:
        for placement in placements:
            page_number = placement.page_number
            if page_number < 1 or page_number > len(pages):
                continue
            page_record = pages[page_number - 1]
            page = document[page_number - 1]
            requested_clip = pymupdf.Rect(*placement.bbox.as_list())
            clip = requested_clip & page.rect
            if clip.is_empty or clip.width <= 0 or clip.height <= 0:
                continue
            bbox = BoundingBox(x0=clip.x0, y0=clip.y0, x1=clip.x1, y1=clip.y1)
            page_area = max(1.0, page_record.width * page_record.height)
            bbox_area = _bbox_area(bbox)
            image_area_ratio = bbox_area / page_area
            overlapping_blocks = []
            native_overlap_records: list[dict[str, object]] = []
            for block in sorted(
                page_record.blocks,
                key=lambda item: (item.physical_order_index, item.block_id),
            ):
                if block.block_type != "text":
                    continue
                intersection = _intersection_area(block.bbox, bbox)
                block_area = _bbox_area(block.bbox)
                if intersection <= 0 or block_area <= 0:
                    continue
                block_coverage = intersection / block_area
                center_inside = (
                    bbox.x0 <= (block.bbox.x0 + block.bbox.x1) / 2 <= bbox.x1
                    and bbox.y0 <= (block.bbox.y0 + block.bbox.y1) / 2 <= bbox.y1
                )
                if block_coverage < 0.2 and not center_inside:
                    continue
                overlapping_blocks.append(block)
                native_overlap_records.append(
                    {
                        "block_id": block.block_id,
                        "bbox": block.bbox.as_list(),
                        "block_coverage_ratio": block_coverage,
                    }
                )
            overlapping_text = " ".join(block.text for block in overlapping_blocks if block.text)
            overlapping_chars = len(overlapping_text.strip())
            # Text-bearing screenshots include both document-like rectangles
            # and wide, shallow prompt/code strips.  The latter previously
            # escaped detection despite carrying hundreds of raster glyphs.
            aspect_ratio = (bbox.x1 - bbox.x0) / max(1.0, bbox.y1 - bbox.y0)
            screenshot_like = (
                placement.pixel_area >= config.raster_min_pixel_area
                and 0.15 <= aspect_ratio <= 10.0
            )
            risky = (
                image_area_ratio >= config.raster_min_area_ratio
                and screenshot_like
                and overlapping_chars <= config.raster_max_overlapping_native_chars
            )
            if not risky:
                continue

            risk_score = min(
                1.0,
                0.45 + min(0.35, image_area_ratio) + (0.2 if overlapping_chars < 40 else 0.1),
            )
            region_id = f"P{page_number:04d}-OCRR{len(records) + 1:04d}"
            image_path = output_dir / f"{region_id.lower()}.png"
            render_scale = 3.0
            pixmap = page.get_pixmap(
                matrix=pymupdf.Matrix(render_scale, render_scale), clip=clip, alpha=False
            )
            pixmap.save(image_path)

            source_image_sha256 = sha256_file(image_path)
            preprocessing: dict[str, object] = {"enabled": False}
            cache_key: str | None = None
            cache_hit = False
            word_records: list[OCRWordRecord] = []
            tesseract_executable = shutil.which("tesseract") if config.enabled else None
            if config.enabled:
                ocr_input, preprocessing = _preprocess_image(image_path, config)
                installed_version = (
                    _tesseract_version(tesseract_executable) if tesseract_executable else None
                )
                cache_key = _ocr_cache_key(
                    source_image_sha256, config, installed_version, preprocessing
                )
                active_cache = cache_dir or output_root / ".legiverted-cache" / "ocr"
                cache_path = active_cache / f"{cache_key}.json"
                cached: dict[str, object] | None = None
                if config.cache_enabled and cache_path.is_file():
                    try:
                        loaded = json.loads(cache_path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        loaded = None
                    if isinstance(loaded, dict) and loaded.get("text"):
                        cached = loaded
                if cached is not None:
                    text = str(cached.get("text") or "")
                    raw_confidence = cached.get("confidence")
                    confidence = (
                        float(raw_confidence) if isinstance(raw_confidence, (int, float)) else None
                    )
                    version = str(cached.get("engine_version") or installed_version or "") or None
                    raw_parameters = cached.get("parameters")
                    parameters = dict(raw_parameters) if isinstance(raw_parameters, dict) else {}
                    cache_hit = True
                else:
                    text, confidence, version, parameters = _run_region_ocr(ocr_input, config)
                    if (
                        config.cache_enabled
                        and text
                        and confidence is not None
                        and confidence >= config.raster_min_confidence
                    ):
                        atomic_write_json(
                            cache_path,
                            {
                                "text": text,
                                "confidence": confidence,
                                "engine_version": version,
                                "parameters": parameters,
                            },
                        )
                try:
                    with Image.open(ocr_input) as processed_image:
                        pixel_width, pixel_height = processed_image.size
                except OSError:
                    pixel_width = pixel_height = 0
                raw_word_boxes = parameters.get("word_boxes", [])
                if config.keep_word_boxes and isinstance(raw_word_boxes, list):
                    for raw_word in raw_word_boxes:
                        if not isinstance(raw_word, dict) or not raw_word.get("text"):
                            continue
                        try:
                            left = float(raw_word["left"])
                            top = float(raw_word["top"])
                            width = float(raw_word["width"])
                            height = float(raw_word["height"])
                        except (KeyError, TypeError, ValueError):
                            continue
                        if pixel_width <= 0 or pixel_height <= 0:
                            continue
                        word_records.append(
                            OCRWordRecord(
                                text=str(raw_word["text"]),
                                confidence=(
                                    float(raw_word["confidence"])
                                    if isinstance(raw_word.get("confidence"), (int, float))
                                    else None
                                ),
                                bbox=BoundingBox(
                                    x0=bbox.x0 + left / pixel_width * (bbox.x1 - bbox.x0),
                                    y0=bbox.y0 + top / pixel_height * (bbox.y1 - bbox.y0),
                                    x1=bbox.x0 + (left + width) / pixel_width * (bbox.x1 - bbox.x0),
                                    y1=bbox.y0
                                    + (top + height) / pixel_height * (bbox.y1 - bbox.y0),
                                ),
                            )
                        )
                if ocr_input != image_path:
                    ocr_input.unlink(missing_ok=True)
            else:
                text, confidence, version = "", None, None
                parameters = {
                    "psm": config.raster_psm,
                    "languages": list(config.languages),
                    "disabled_by_configuration": True,
                }
            parameters["detection"] = {
                "aspect_ratio": aspect_ratio,
                "image_area_ratio": image_area_ratio,
                "pixel_area": placement.pixel_area,
                "overlapping_native_chars": overlapping_chars,
                "overlapping_native_block_ids": [block.block_id for block in overlapping_blocks],
                "native_block_overlaps": native_overlap_records,
            }
            parameters["source_region"] = {
                "physical_page": page_number,
                "requested_bbox": placement.bbox.as_list(),
                "clipped_bbox": bbox.as_list(),
                "page_size": [page_record.width, page_record.height],
                "page_rotation": page.rotation,
                "render_scale": render_scale,
                "rendered_pixels": [pixmap.width, pixmap.height],
                "source_asset_ids": placement.source_asset_ids,
                "source_asset_sha256": placement.source_asset_sha256,
                "crop_sha256": source_image_sha256,
            }
            engine_text_detected = bool(text.strip())
            duplicate_native, duplicate_metrics = _native_duplicate_metrics(text, overlapping_text)
            duplicate_native = engine_text_detected and duplicate_native
            parameters["native_text_comparison"] = duplicate_metrics
            parameters["native_text_duplicate_suppressed"] = duplicate_native
            if duplicate_native:
                text = ""
                word_records = []
            low_confidence = confidence is None or confidence < config.raster_min_confidence
            if not config.enabled:
                outcome = "disabled"
            elif tesseract_executable is None:
                outcome = "engine_unavailable"
            elif not engine_text_detected:
                outcome = "no_text"
            elif duplicate_native:
                outcome = "resolved_by_native_text"
            elif low_confidence:
                outcome = "low_confidence"
            else:
                outcome = "success"
            succeeded = engine_text_detected and not duplicate_native
            parameters["outcome"] = outcome
            parameters["engine_text_detected"] = engine_text_detected
            parameters["usable_for_semantics"] = outcome == "success"
            parameters["residual_risk"] = outcome not in {
                "success",
                "resolved_by_native_text",
            }
            records.append(
                OCRRegionRecord(
                    region_id=region_id,
                    page_number=page_number,
                    bbox=bbox,
                    source="embedded_image",
                    source_asset_ids=placement.source_asset_ids,
                    image_area_ratio=image_area_ratio,
                    overlapping_native_chars=overlapping_chars,
                    risk_score=risk_score,
                    screenshot_like=screenshot_like,
                    ocr_attempted=(config.enabled and tesseract_executable is not None),
                    ocr_succeeded=succeeded,
                    text=text,
                    engine="tesseract" if tesseract_executable else None,
                    engine_version=version,
                    languages=list(config.languages),
                    confidence=confidence,
                    parameters=parameters,
                    words=word_records,
                    image_path=relative_posix(image_path, output_root),
                    low_confidence=low_confidence,
                    cache_key=cache_key,
                    cache_hit=cache_hit,
                    source_image_sha256=source_image_sha256,
                    preprocessing=preprocessing,
                )
            )
    return records
