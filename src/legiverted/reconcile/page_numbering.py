from __future__ import annotations

import re
from dataclasses import dataclass

from legiverted.models import BoundingBox, PrintedPageLabel, TextBlock

_PAGE_NUMBER_RE = re.compile(r"^(?:\d{1,7}|[ivxlcdm]{1,12})$", re.IGNORECASE)


@dataclass(frozen=True)
class PageNumberCandidate:
    value: str
    bbox: BoundingBox
    source: str
    base_score: float


def detect_page_number_candidates(
    blocks: list[TextBlock], page_width: float, page_height: float
) -> list[PageNumberCandidate]:
    candidates: list[PageNumberCandidate] = []
    top_limit = page_height * 0.12
    bottom_limit = page_height * 0.88

    for block in blocks:
        if block.block_type != "text":
            continue
        text = " ".join(block.text.split()).strip().strip("\u2013\u2014-\u00b7\u2022")
        if not _PAGE_NUMBER_RE.fullmatch(text):
            continue
        center_x = (block.bbox.x0 + block.bbox.x1) / 2
        if block.bbox.y1 <= top_limit:
            edge_distance = block.bbox.y0 / max(page_height, 1)
            source = "detected_header"
        elif block.bbox.y0 >= bottom_limit:
            edge_distance = (page_height - block.bbox.y1) / max(page_height, 1)
            source = "detected_footer"
        else:
            continue

        horizontal_bonus = 0.08 if center_x < page_width * 0.25 or center_x > page_width * 0.75 else 0.03
        short_bonus = 0.10 if len(text) <= 5 else 0.04
        edge_bonus = max(0.0, 0.25 - edge_distance)
        candidates.append(
            PageNumberCandidate(
                value=text,
                bbox=block.bbox,
                source=source,
                base_score=min(0.86, 0.42 + horizontal_bonus + short_bonus + edge_bonus),
            )
        )
    return candidates


def _roman_to_int(value: str) -> int | None:
    roman = value.upper()
    if not roman or any(char not in "IVXLCDM" for char in roman):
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


def reconcile_printed_page_labels(
    candidate_sets: list[list[PageNumberCandidate]],
) -> list[PrintedPageLabel | None]:
    chosen: list[PageNumberCandidate | None] = [candidates[0] if candidates else None for candidates in candidate_sets]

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
            if best is None or score > best[0]:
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
