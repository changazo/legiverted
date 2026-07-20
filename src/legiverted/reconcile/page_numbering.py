from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from legiverted.models import BoundingBox, PrintedPageLabel, TextBlock

_PAGE_NUMBER_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:\d{1,7}|[ivxlcdm]{1,12})(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_SPACED_DIGIT_TOKEN_RE = re.compile(r"(?<!\d)(?:\d[ \t]+){1,6}\d(?!\d)")
_SPACED_ROMAN_SEGMENT_RE = re.compile(
    r"(?:^|\|)\s*((?:[ivxlcdm][ \t]+){1,11}[ivxlcdm])\s*(?=$|\|)",
    re.IGNORECASE,
)
_ROMAN_CANONICAL_RE = re.compile(
    r"^M{0,4}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})$",
    re.IGNORECASE,
)
_MONTH_RE = re.compile(
    r"\b(?:JAN(?:UARY)?|FEB(?:RUARY)?|MAR(?:CH)?|APR(?:IL)?|MAY|JUN(?:E)?|"
    r"JUL(?:Y)?|AUG(?:UST)?|SEP(?:TEMBER)?|OCT(?:OBER)?|NOV(?:EMBER)?|DEC(?:EMBER)?)\b",
    re.IGNORECASE,
)
_VOLUME_BEFORE_RE = re.compile(r"(?:\bVOL(?:UME)?\.?|\bNO\.?)\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class PageNumberCandidate:
    value: str
    bbox: BoundingBox
    source: str
    base_score: float
    source_block_id: str | None = None
    source_text: str | None = None
    token_start: int | None = None
    token_end: int | None = None
    detection_method: str = "edge_block_token"


@dataclass(frozen=True)
class _TokenSource:
    text: str
    bbox: BoundingBox
    character_boxes: tuple[tuple[int, int, BoundingBox], ...] = ()


def _token_sources(block: TextBlock) -> Iterable[_TokenSource]:
    if block.lines:
        for line in block.lines:
            if not line.text:
                continue
            offset = 0
            character_boxes: list[tuple[int, int, BoundingBox]] = []
            for span in line.spans:
                end = offset + len(span.text)
                if span.text:
                    character_boxes.append((offset, end, span.bbox))
                offset = end
            yield _TokenSource(
                text=line.text,
                bbox=line.bbox,
                character_boxes=tuple(character_boxes),
            )
        return
    yield _TokenSource(text=block.text, bbox=block.bbox)


def _token_bbox(source: _TokenSource, start: int, end: int) -> BoundingBox:
    """Estimate the token box within a span/block while preserving its exact edge region."""

    overlapping_boxes = [
        bbox
        for span_start, span_end, bbox in source.character_boxes
        if span_end > start and span_start < end
    ]
    if overlapping_boxes:
        return BoundingBox(
            x0=min(bbox.x0 for bbox in overlapping_boxes),
            y0=min(bbox.y0 for bbox in overlapping_boxes),
            x1=max(bbox.x1 for bbox in overlapping_boxes),
            y1=max(bbox.y1 for bbox in overlapping_boxes),
        )
    length = max(len(source.text), 1)
    width = source.bbox.x1 - source.bbox.x0
    height = source.bbox.y1 - source.bbox.y0
    if height > width * 1.8:
        y0 = source.bbox.y0 + height * start / length
        y1 = source.bbox.y0 + height * end / length
        return BoundingBox(x0=source.bbox.x0, y0=y0, x1=source.bbox.x1, y1=y1)
    x0 = source.bbox.x0 + width * start / length
    x1 = source.bbox.x0 + width * end / length
    return BoundingBox(x0=x0, y0=source.bbox.y0, x1=x1, y1=source.bbox.y1)


def _is_valid_token(value: str) -> bool:
    if value.isdigit():
        return True
    return bool(value and _ROMAN_CANONICAL_RE.fullmatch(value))


def _context_adjustment(text: str, start: int, end: int) -> float:
    prefix = text[:start]
    suffix = text[end:]
    adjustment = 0.0
    compact_prefix = re.sub(r"\s+", "", prefix[-40:])
    if _VOLUME_BEFORE_RE.search(compact_prefix):
        adjustment -= 0.20
    nearby = text[max(0, start - 36) : min(len(text), end + 36)]
    if _MONTH_RE.search(re.sub(r"\s+", "", nearby)):
        adjustment -= 0.07
    if not suffix.strip(" \t\r\n|/,:;\u00b7\u2022\u2013\u2014-"):
        adjustment += 0.10
    if not prefix.strip(" \t\r\n|/,:;\u00b7\u2022\u2013\u2014-") and not suffix.strip(
        " \t\r\n|/,:;\u00b7\u2022\u2013\u2014-"
    ):
        adjustment += 0.10
    return adjustment


def _token_matches(text: str) -> Iterable[tuple[str, int, int]]:
    occupied: list[tuple[int, int]] = []
    for match in _SPACED_DIGIT_TOKEN_RE.finditer(text):
        value = re.sub(r"\s+", "", match.group(0))
        occupied.append((match.start(), match.end()))
        yield value, match.start(), match.end()
    for match in _SPACED_ROMAN_SEGMENT_RE.finditer(text):
        start, end = match.span(1)
        value = re.sub(r"\s+", "", match.group(1))
        if _is_valid_token(value):
            occupied.append((start, end))
            yield value, start, end
    for match in _PAGE_NUMBER_TOKEN_RE.finditer(text):
        if any(match.end() > start and match.start() < end for start, end in occupied):
            continue
        yield match.group(0), match.start(), match.end()


def detect_page_number_candidates(
    blocks: list[TextBlock], page_width: float, page_height: float
) -> list[PageNumberCandidate]:
    candidates: list[PageNumberCandidate] = []
    top_limit = page_height * 0.12
    bottom_limit = page_height * 0.88

    for block in blocks:
        if block.block_type != "text":
            continue
        if block.bbox.y1 <= top_limit:
            edge_distance = block.bbox.y0 / max(page_height, 1)
            source = "detected_header"
        elif block.bbox.y0 >= bottom_limit:
            edge_distance = (page_height - block.bbox.y1) / max(page_height, 1)
            source = "detected_footer"
        else:
            continue

        for token_source in _token_sources(block):
            for value, token_start, token_end in _token_matches(token_source.text):
                if not _is_valid_token(value):
                    continue
                token_bbox = _token_bbox(token_source, token_start, token_end)
                center_x = (token_bbox.x0 + token_bbox.x1) / 2
                horizontal_bonus = (
                    0.08
                    if center_x < page_width * 0.25 or center_x > page_width * 0.75
                    else 0.03
                )
                short_bonus = 0.04 if len(value) <= 5 else 0.01
                edge_bonus = max(0.0, 0.25 - edge_distance)
                context_adjustment = _context_adjustment(
                    token_source.text, token_start, token_end
                )
                candidates.append(
                    PageNumberCandidate(
                        value=value,
                        bbox=token_bbox,
                        source=source,
                        base_score=max(
                            0.05,
                            min(
                                0.90,
                                0.34
                                + horizontal_bonus
                                + short_bonus
                                + edge_bonus
                                + context_adjustment,
                            ),
                        ),
                        source_block_id=block.block_id,
                        source_text=block.text,
                        token_start=token_start,
                        token_end=token_end,
                    )
                )
    candidates.sort(key=lambda item: (-item.base_score, item.bbox.x0, item.value))
    return candidates


def _roman_to_int(value: str) -> int | None:
    roman = value.upper()
    if not roman or not _ROMAN_CANONICAL_RE.fullmatch(roman):
        return None
    values = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    total = 0
    previous = 0
    for char in reversed(roman):
        current = values[char]
        total += -current if current < previous else current
        previous = max(previous, current)
    return total

def numeric_value(value: str) -> int | None:
    if value.isdigit():
        return int(value)
    return _roman_to_int(value)


def _label_numeric_value(value: str | None) -> int | None:
    if value is None:
        return None
    normalized = value.strip()
    match = _PAGE_NUMBER_TOKEN_RE.fullmatch(normalized)
    return numeric_value(normalized) if match and _is_valid_token(normalized) else None


def reconcile_printed_page_labels(
    candidate_sets: list[list[PageNumberCandidate]],
    *,
    pdf_page_labels: Sequence[str | None] | None = None,
) -> list[PrintedPageLabel | None]:
    """Choose edge tokens using adjacent-page continuity and PDF-label corroboration."""

    chosen: list[PageNumberCandidate | None] = [None for _ in candidate_sets]

    for index, candidates in enumerate(candidate_sets):
        best: tuple[float, PageNumberCandidate] | None = None
        for candidate in candidates:
            score = candidate.base_score
            candidate_number = numeric_value(candidate.value)
            if candidate_number is not None:
                for neighbor_index, expected_delta in ((index - 1, -1), (index + 1, 1)):
                    if 0 <= neighbor_index < len(candidate_sets):
                        neighbor_numbers = {
                            numeric_value(other.value) for other in candidate_sets[neighbor_index]
                        }
                        if candidate_number + expected_delta in neighbor_numbers:
                            score += 0.10
                if pdf_page_labels is not None and index < len(pdf_page_labels):
                    internal_number = _label_numeric_value(pdf_page_labels[index])
                    if internal_number == candidate_number:
                        score += 0.06
            tie_key = (score, candidate.base_score, candidate.bbox.x0)
            if best is None or tie_key > (best[0], best[1].base_score, best[1].bbox.x0):
                best = (score, candidate)
        chosen[index] = best[1] if best else None

    results: list[PrintedPageLabel | None] = []
    for index, selected in enumerate(chosen):
        if selected is not None:
            score = selected.base_score
            current_number = numeric_value(selected.value)
            if current_number is not None:
                previous = chosen[index - 1] if index > 0 else None
                following = chosen[index + 1] if index + 1 < len(chosen) else None
                if previous and numeric_value(previous.value) == current_number - 1:
                    score += 0.07
                if following and numeric_value(following.value) == current_number + 1:
                    score += 0.07
                if (
                    pdf_page_labels is not None
                    and index < len(pdf_page_labels)
                    and _label_numeric_value(pdf_page_labels[index]) == current_number
                ):
                    score += 0.05
            results.append(
                PrintedPageLabel(
                    value=selected.value,
                    source=selected.source,  # type: ignore[arg-type]
                    bbox=selected.bbox,
                    confidence=min(score, 0.99),
                )
            )
            continue

        results.append(None)
    return results
