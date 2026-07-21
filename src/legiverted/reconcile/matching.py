from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from typing import Any, Literal, TypeVar

from legiverted.models import BoundingBox

MappingRelationship = Literal[
    "one_to_one",
    "one_to_many",
    "many_to_one",
    "unresolved_native",
    "unresolved_docling",
]
MappingStatus = Literal["matched", "unresolved"]

_NONWORD_RE = re.compile(r"[^\w]+", re.UNICODE)
_WHITESPACE_RE = re.compile(r"\s+")
_MIN_PAIR_TOTAL = 0.46
_MIN_GROUP_TOTAL = 0.55
_MIN_GROUP_TEXT = 0.62
_MAX_GROUP_SIZE = 3
_MIN_SPATIAL_FRAGMENT_TEXT = 0.96
_MIN_SPATIAL_FRAGMENT_BBOX = 0.80
_MAX_SPATIAL_FRAGMENT_LENGTH_DRIFT = 0.03
_ItemT = TypeVar("_ItemT")


@dataclass(frozen=True)
class NativeAlignmentItem:
    block_id: str
    order_index: int
    text: str
    bbox: BoundingBox
    role: str | None = None


@dataclass(frozen=True)
class DoclingAlignmentItem:
    element_id: str
    order_index: int
    text: str
    bbox: BoundingBox | None = None
    role: str | None = None
    confidence: float = 1.0


@dataclass(frozen=True)
class MappingScores:
    text: float
    bbox: float
    role: float
    sequence: float
    total: float

    def to_dict(self) -> dict[str, float]:
        return {
            "text": self.text,
            "bbox": self.bbox,
            "role": self.role,
            "sequence": self.sequence,
            "total": self.total,
        }


@dataclass(frozen=True)
class SemanticMappingRecord:
    mapping_id: str
    page_number: int
    relationship: MappingRelationship
    status: MappingStatus
    native_block_ids: tuple[str, ...]
    docling_element_ids: tuple[str, ...]
    scores: MappingScores
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "mapping_id": self.mapping_id,
            "page_number": self.page_number,
            "relationship": self.relationship,
            "status": self.status,
            "native_block_ids": list(self.native_block_ids),
            "docling_element_ids": list(self.docling_element_ids),
            "scores": self.scores.to_dict(),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class AlignmentResult:
    records: tuple[SemanticMappingRecord, ...]

    @property
    def matched_records(self) -> tuple[SemanticMappingRecord, ...]:
        return tuple(record for record in self.records if record.status == "matched")

    @property
    def matched_native_ids(self) -> frozenset[str]:
        return frozenset(
            block_id for record in self.matched_records for block_id in record.native_block_ids
        )

    @property
    def matched_docling_ids(self) -> frozenset[str]:
        return frozenset(
            element_id
            for record in self.matched_records
            for element_id in record.docling_element_ids
        )


@dataclass(frozen=True)
class _Candidate:
    native_items: tuple[NativeAlignmentItem, ...]
    docling_items: tuple[DoclingAlignmentItem, ...]
    scores: MappingScores

    @property
    def relationship(self) -> MappingRelationship:
        if len(self.native_items) == len(self.docling_items) == 1:
            return "one_to_one"
        if len(self.native_items) == 1:
            return "one_to_many"
        return "many_to_one"


def _normalized_text(value: str) -> str:
    # NFKC makes converter-specific compatibility glyphs (notably ligatures)
    # comparable without changing either evidence string.  Soft hyphens are
    # layout hints rather than semantic characters and are ignored only for
    # alignment scoring.
    clean = unicodedata.normalize("NFKC", value).replace("\u00ad", "")
    clean = _WHITESPACE_RE.sub(" ", clean).strip().casefold()
    return _NONWORD_RE.sub(" ", clean).strip()


def _text_similarity(left_value: str, right_value: str) -> float:
    left = _normalized_text(left_value)
    right = _normalized_text(right_value)
    if not left or not right:
        return 0.0
    sequence = SequenceMatcher(None, left, right, autojunk=False).ratio()
    shorter, longer = (left, right) if len(left) <= len(right) else (right, left)
    containment = (
        min(0.96, 0.72 + len(shorter) / max(len(longer), 1) * 0.24)
        if len(shorter) >= 8 and shorter in longer
        else 0.0
    )
    left_tokens = set(left.split())
    right_tokens = set(right.split())
    token_score = len(left_tokens & right_tokens) / max(len(left_tokens | right_tokens), 1)
    return max(sequence, containment, token_score)


def _union_bbox(boxes: tuple[BoundingBox, ...]) -> BoundingBox | None:
    if not boxes:
        return None
    return BoundingBox(
        x0=min(box.x0 for box in boxes),
        y0=min(box.y0 for box in boxes),
        x1=max(box.x1 for box in boxes),
        y1=max(box.y1 for box in boxes),
    )


def _bbox_score(
    native_bbox: BoundingBox | None,
    docling_bbox: BoundingBox | None,
    page_diagonal: float,
) -> float:
    if native_bbox is None or docling_bbox is None:
        return 0.0
    x0 = max(native_bbox.x0, docling_bbox.x0)
    y0 = max(native_bbox.y0, docling_bbox.y0)
    x1 = min(native_bbox.x1, docling_bbox.x1)
    y1 = min(native_bbox.y1, docling_bbox.y1)
    intersection = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    native_area = max(1.0, (native_bbox.x1 - native_bbox.x0) * (native_bbox.y1 - native_bbox.y0))
    docling_area = max(
        1.0,
        (docling_bbox.x1 - docling_bbox.x0) * (docling_bbox.y1 - docling_bbox.y0),
    )
    overlap = intersection / min(native_area, docling_area)
    center_distance = math.hypot(
        (native_bbox.x0 + native_bbox.x1 - docling_bbox.x0 - docling_bbox.x1) / 2.0,
        (native_bbox.y0 + native_bbox.y1 - docling_bbox.y0 - docling_bbox.y1) / 2.0,
    )
    proximity = 1.0 - min(1.0, center_distance / max(page_diagonal, 1.0))
    return overlap * 0.72 + proximity * 0.28


def _role_score(
    native_items: tuple[NativeAlignmentItem, ...],
    docling_items: tuple[DoclingAlignmentItem, ...],
) -> float:
    native_roles = {item.role for item in native_items if item.role not in {None, "unknown"}}
    docling_roles = {item.role for item in docling_items if item.role not in {None, "unknown"}}
    if not native_roles or not docling_roles:
        return 0.0
    return 1.0 if native_roles & docling_roles else 0.0


def _sequence_score(
    native_items: tuple[NativeAlignmentItem, ...],
    docling_items: tuple[DoclingAlignmentItem, ...],
    native_count: int,
    docling_count: int,
) -> float:
    native_position = sum(item.order_index for item in native_items) / len(native_items)
    docling_position = sum(item.order_index for item in docling_items) / len(docling_items)
    native_position /= max(native_count - 1, 1)
    docling_position /= max(docling_count - 1, 1)
    return max(0.0, 1.0 - abs(native_position - docling_position))


def _score_candidate(
    native_items: tuple[NativeAlignmentItem, ...],
    docling_items: tuple[DoclingAlignmentItem, ...],
    *,
    native_count: int,
    docling_count: int,
    page_diagonal: float,
) -> MappingScores:
    native_text = " ".join(item.text for item in native_items)
    docling_text = " ".join(item.text for item in docling_items)
    text_score = _text_similarity(native_text, docling_text)
    native_bbox = _union_bbox(tuple(item.bbox for item in native_items))
    docling_bbox = _union_bbox(tuple(item.bbox for item in docling_items if item.bbox is not None))
    bbox_score = _bbox_score(native_bbox, docling_bbox, page_diagonal)
    role_score = _role_score(native_items, docling_items)
    sequence_score = _sequence_score(native_items, docling_items, native_count, docling_count)
    confidence = min(item.confidence for item in docling_items)
    total = min(
        1.0,
        (text_score * 0.56 + bbox_score * 0.28 + role_score * 0.08 + sequence_score * 0.08)
        * confidence,
    )
    return MappingScores(
        text=text_score,
        bbox=bbox_score,
        role=role_score,
        sequence=sequence_score,
        total=total,
    )


def _pair_is_plausible(scores: MappingScores) -> bool:
    has_signal = (
        scores.text >= 0.82 or scores.bbox >= 0.68 or (scores.text >= 0.20 and scores.bbox >= 0.38)
    )
    return has_signal and scores.total >= _MIN_PAIR_TOTAL


def _group_is_plausible(candidate: _Candidate, base: _Candidate) -> bool:
    scores = candidate.scores
    if scores.total < _MIN_GROUP_TOTAL or scores.text < _MIN_GROUP_TEXT:
        return False
    # Group only when concatenating adjacent fragments improves the textual
    # explanation. This prevents repeated identical blocks from being consumed
    # merely because they share one strong candidate.
    return scores.text >= base.scores.text + 0.04


def _minimum_cost_assignment(utilities: list[list[float]]) -> list[int]:
    """Return one assigned column per row using deterministic Hungarian matching."""

    row_count = len(utilities)
    if row_count == 0:
        return []
    column_count = len(utilities[0])
    if column_count < row_count:
        raise ValueError("assignment requires at least as many columns as rows")
    u = [0.0] * (row_count + 1)
    v = [0.0] * (column_count + 1)
    p = [0] * (column_count + 1)
    way = [0] * (column_count + 1)
    for row in range(1, row_count + 1):
        p[0] = row
        column0 = 0
        min_values = [math.inf] * (column_count + 1)
        used = [False] * (column_count + 1)
        while True:
            used[column0] = True
            row0 = p[column0]
            delta = math.inf
            column1 = 0
            for column in range(1, column_count + 1):
                if used[column]:
                    continue
                cost = -utilities[row0 - 1][column - 1]
                current = cost - u[row0] - v[column]
                if current < min_values[column]:
                    min_values[column] = current
                    way[column] = column0
                if min_values[column] < delta:
                    delta = min_values[column]
                    column1 = column
            for column in range(column_count + 1):
                if used[column]:
                    u[p[column]] += delta
                    v[column] -= delta
                else:
                    min_values[column] -= delta
            column0 = column1
            if p[column0] == 0:
                break
        while True:
            column1 = way[column0]
            p[column0] = p[column1]
            column0 = column1
            if column0 == 0:
                break
    assignment = [-1] * row_count
    for column in range(1, column_count + 1):
        if p[column] != 0:
            assignment[p[column] - 1] = column - 1
    return assignment


def _one_to_one_candidates(
    native_items: tuple[NativeAlignmentItem, ...],
    docling_items: tuple[DoclingAlignmentItem, ...],
    page_diagonal: float,
) -> tuple[dict[tuple[str, str], _Candidate], list[list[float]]]:
    candidates: dict[tuple[str, str], _Candidate] = {}
    utilities: list[list[float]] = []
    for native in native_items:
        row: list[float] = []
        for docling in docling_items:
            scores = _score_candidate(
                (native,),
                (docling,),
                native_count=len(native_items),
                docling_count=len(docling_items),
                page_diagonal=page_diagonal,
            )
            candidate = _Candidate((native,), (docling,), scores)
            plausible = _pair_is_plausible(scores)
            if plausible:
                candidates[(native.block_id, docling.element_id)] = candidate
            row.append(scores.total if plausible else -1.0)
        # A private dummy column lets this native item remain unresolved. The
        # other dummy columns are equivalent, and stable iteration breaks ties.
        row.extend(0.0 for _ in native_items)
        utilities.append(row)
    return candidates, utilities


def _candidate_windows(
    items: tuple[_ItemT, ...], anchor_index: int
) -> tuple[tuple[_ItemT, ...], ...]:
    windows: list[tuple[_ItemT, ...]] = []
    for size in range(2, min(_MAX_GROUP_SIZE, len(items)) + 1):
        minimum_start = max(0, anchor_index - size + 1)
        maximum_start = min(anchor_index, len(items) - size)
        for start in range(minimum_start, maximum_start + 1):
            windows.append(items[start : start + size])
    return tuple(windows)


def _augment_grouped_relations(
    base_mappings: list[_Candidate],
    native_items: tuple[NativeAlignmentItem, ...],
    docling_items: tuple[DoclingAlignmentItem, ...],
    page_diagonal: float,
) -> list[_Candidate]:
    mapped_native = {
        item.block_id for candidate in base_mappings for item in candidate.native_items
    }
    mapped_docling = {
        item.element_id for candidate in base_mappings for item in candidate.docling_items
    }
    proposals: list[tuple[int, float, str, str, int, _Candidate]] = []
    native_positions = {item.block_id: index for index, item in enumerate(native_items)}
    docling_positions = {item.element_id: index for index, item in enumerate(docling_items)}
    for base_index, base in enumerate(base_mappings):
        native = base.native_items[0]
        docling = base.docling_items[0]
        for docling_window in _candidate_windows(
            docling_items, docling_positions[docling.element_id]
        ):
            if any(
                window_item.element_id != docling.element_id
                and window_item.element_id in mapped_docling
                for window_item in docling_window
            ):
                continue
            candidate = _Candidate(
                (native,),
                docling_window,
                _score_candidate(
                    (native,),
                    docling_window,
                    native_count=len(native_items),
                    docling_count=len(docling_items),
                    page_diagonal=page_diagonal,
                ),
            )
            if _group_is_plausible(candidate, base):
                proposals.append(
                    (
                        len(docling_window) - 1,
                        candidate.scores.total,
                        native.block_id,
                        docling_window[0].element_id,
                        base_index,
                        candidate,
                    )
                )
        for native_window in _candidate_windows(native_items, native_positions[native.block_id]):
            if any(
                window_item.block_id != native.block_id and window_item.block_id in mapped_native
                for window_item in native_window
            ):
                continue
            candidate = _Candidate(
                native_window,
                (docling,),
                _score_candidate(
                    native_window,
                    (docling,),
                    native_count=len(native_items),
                    docling_count=len(docling_items),
                    page_diagonal=page_diagonal,
                ),
            )
            if _group_is_plausible(candidate, base):
                proposals.append(
                    (
                        len(native_window) - 1,
                        candidate.scores.total,
                        native_window[0].block_id,
                        docling.element_id,
                        base_index,
                        candidate,
                    )
                )
    proposals.sort(key=lambda item: (-item[0], -item[1], item[2], item[3]))
    result = list(base_mappings)
    augmented_bases: set[int] = set()
    for _extra_count, _score, _native_id, _docling_id, base_index, candidate in proposals:
        if base_index in augmented_bases:
            continue
        extra_native_ids = {
            item.block_id
            for item in candidate.native_items
            if item.block_id
            not in {base_item.block_id for base_item in result[base_index].native_items}
        }
        extra_docling_ids = {
            item.element_id
            for item in candidate.docling_items
            if item.element_id
            not in {base_item.element_id for base_item in result[base_index].docling_items}
        }
        if extra_native_ids & mapped_native or extra_docling_ids & mapped_docling:
            continue
        result[base_index] = candidate
        mapped_native.update(extra_native_ids)
        mapped_docling.update(extra_docling_ids)
        augmented_bases.add(base_index)
    return result


def _bbox_contains_fragment(
    native_bbox: BoundingBox,
    fragment_bbox: BoundingBox | None,
    *,
    page_diagonal: float,
) -> bool:
    """Return whether a small Docling fragment belongs spatially to a native box.

    Vector-heavy PDFs often expose one native text block but one Docling item
    per glyph or label.  Center containment is stable for that representation,
    while the small tolerance absorbs sub-point extractor rounding.  Textual
    conservation is checked separately before any relation is accepted.
    """

    if fragment_bbox is None:
        return False
    tolerance = max(1.0, page_diagonal * 0.002)
    center_x = (fragment_bbox.x0 + fragment_bbox.x1) / 2.0
    center_y = (fragment_bbox.y0 + fragment_bbox.y1) / 2.0
    return (
        native_bbox.x0 - tolerance <= center_x <= native_bbox.x1 + tolerance
        and native_bbox.y0 - tolerance <= center_y <= native_bbox.y1 + tolerance
    )


def _spatial_fragment_group_is_plausible(
    candidate: _Candidate,
    base: _Candidate,
) -> bool:
    """Require near-lossless text conservation before absorbing many fragments."""

    native_text = _normalized_text(" ".join(item.text for item in candidate.native_items))
    docling_text = _normalized_text(" ".join(item.text for item in candidate.docling_items))
    if not native_text or not docling_text:
        return False
    length_ratio = len(docling_text) / len(native_text)
    return (
        abs(1.0 - length_ratio) <= _MAX_SPATIAL_FRAGMENT_LENGTH_DRIFT
        and candidate.scores.text >= _MIN_SPATIAL_FRAGMENT_TEXT
        and candidate.scores.bbox >= _MIN_SPATIAL_FRAGMENT_BBOX
        and candidate.scores.text >= base.scores.text + 0.04
        and candidate.scores.total >= base.scores.total
    )


def _augment_spatial_fragment_relations(
    base_mappings: list[_Candidate],
    docling_items: tuple[DoclingAlignmentItem, ...],
    *,
    native_count: int,
    page_diagonal: float,
) -> tuple[list[_Candidate], frozenset[str]]:
    """Expand anchored 1:N relations for losslessly reconstructed fragments.

    This deliberately starts from an already selected native/Docling anchor.
    It cannot manufacture a mapping from proximity alone, cannot reuse an
    element, and accepts a larger group only when its normalized text almost
    exactly reconstructs the native evidence.  The unbounded group size is
    intentional: vector figures can yield hundreds of one-glyph Docling items
    for one PyMuPDF block.
    """

    result = list(base_mappings)
    mapped_docling_ids = {
        item.element_id for candidate in result for item in candidate.docling_items
    }
    proposals: list[tuple[int, float, float, str, int, _Candidate]] = []
    for base_index, base in enumerate(result):
        if len(base.native_items) != 1:
            continue
        native = base.native_items[0]
        extras = tuple(
            item
            for item in docling_items
            if item.element_id not in mapped_docling_ids
            and _bbox_contains_fragment(
                native.bbox,
                item.bbox,
                page_diagonal=page_diagonal,
            )
        )
        if not extras:
            continue
        combined = tuple(
            sorted(
                (*base.docling_items, *extras),
                key=lambda item: (item.order_index, item.element_id),
            )
        )
        candidate = _Candidate(
            (native,),
            combined,
            _score_candidate(
                (native,),
                combined,
                native_count=native_count,
                docling_count=len(docling_items),
                page_diagonal=page_diagonal,
            ),
        )
        if _spatial_fragment_group_is_plausible(candidate, base):
            proposals.append(
                (
                    len(extras),
                    candidate.scores.text,
                    candidate.scores.total,
                    native.block_id,
                    base_index,
                    candidate,
                )
            )

    # Prefer the explanation that conserves the largest fragment set.  Anchors
    # remain immutable and overlapping proposals cannot reuse an extra item.
    proposals.sort(key=lambda item: (-item[0], -item[1], -item[2], item[3]))
    expanded_native_ids: set[str] = set()
    for _count, _text, _total, native_id, base_index, candidate in proposals:
        base_ids = {item.element_id for item in result[base_index].docling_items}
        extra_ids = {
            item.element_id for item in candidate.docling_items if item.element_id not in base_ids
        }
        if extra_ids & mapped_docling_ids:
            continue
        result[base_index] = candidate
        mapped_docling_ids.update(extra_ids)
        expanded_native_ids.add(native_id)
    return result, frozenset(expanded_native_ids)


def _unresolved_scores(
    candidates: dict[tuple[str, str], _Candidate],
    *,
    native_id: str | None = None,
    docling_id: str | None = None,
) -> tuple[MappingScores, str]:
    relevant = [
        candidate
        for (candidate_native_id, candidate_docling_id), candidate in candidates.items()
        if (native_id is None or candidate_native_id == native_id)
        and (docling_id is None or candidate_docling_id == docling_id)
    ]
    if not relevant:
        return MappingScores(0.0, 0.0, 0.0, 0.0, 0.0), "no_plausible_candidate"
    best = max(
        relevant,
        key=lambda candidate: (
            candidate.scores.total,
            candidate.native_items[0].block_id,
            candidate.docling_items[0].element_id,
        ),
    )
    return best.scores, "conflict_with_higher_scoring_mapping"


def align_docling_to_native(
    native_items: list[NativeAlignmentItem],
    docling_items: list[DoclingAlignmentItem],
    *,
    page_number: int,
    page_width: float,
    page_height: float,
) -> AlignmentResult:
    """Globally align page-local items without implicit candidate reuse.

    One-to-one assignments are solved together. Adjacent unmatched fragments
    may then extend exactly one assignment into an explicit one-to-many or
    many-to-one relation when concatenation materially improves text agreement.
    Every input item appears in at most one mapping record.
    """

    native = tuple(sorted(native_items, key=lambda item: (item.order_index, item.block_id)))
    docling = tuple(sorted(docling_items, key=lambda item: (item.order_index, item.element_id)))
    page_diagonal = math.hypot(page_width, page_height)
    candidates, utilities = _one_to_one_candidates(native, docling, page_diagonal)
    assignment = _minimum_cost_assignment(utilities) if native else []
    base_mappings: list[_Candidate] = []
    for native_index, column in enumerate(assignment):
        if column < 0 or column >= len(docling):
            continue
        candidate = candidates.get((native[native_index].block_id, docling[column].element_id))
        if candidate is not None:
            base_mappings.append(candidate)
    matched = _augment_grouped_relations(base_mappings, native, docling, page_diagonal)
    matched, spatially_expanded_native_ids = _augment_spatial_fragment_relations(
        matched,
        docling,
        native_count=len(native),
        page_diagonal=page_diagonal,
    )
    matched_native_ids = {item.block_id for candidate in matched for item in candidate.native_items}
    matched_docling_ids = {
        item.element_id for candidate in matched for item in candidate.docling_items
    }
    provisional: list[SemanticMappingRecord] = []
    for candidate in matched:
        provisional.append(
            SemanticMappingRecord(
                mapping_id="pending",
                page_number=page_number,
                relationship=candidate.relationship,
                status="matched",
                native_block_ids=tuple(item.block_id for item in candidate.native_items),
                docling_element_ids=tuple(item.element_id for item in candidate.docling_items),
                scores=candidate.scores,
                reason=(
                    "spatial_fragment_group_text_conserved"
                    if any(
                        item.block_id in spatially_expanded_native_ids
                        for item in candidate.native_items
                    )
                    else "globally_selected_sequence_aware_candidate"
                ),
            )
        )
    for native_item in native:
        if native_item.block_id in matched_native_ids:
            continue
        scores, reason = _unresolved_scores(candidates, native_id=native_item.block_id)
        provisional.append(
            SemanticMappingRecord(
                mapping_id="pending",
                page_number=page_number,
                relationship="unresolved_native",
                status="unresolved",
                native_block_ids=(native_item.block_id,),
                docling_element_ids=(),
                scores=scores,
                reason=reason,
            )
        )
    for docling_item in docling:
        if docling_item.element_id in matched_docling_ids:
            continue
        scores, reason = _unresolved_scores(candidates, docling_id=docling_item.element_id)
        provisional.append(
            SemanticMappingRecord(
                mapping_id="pending",
                page_number=page_number,
                relationship="unresolved_docling",
                status="unresolved",
                native_block_ids=(),
                docling_element_ids=(docling_item.element_id,),
                scores=scores,
                reason=reason,
            )
        )
    native_positions = {item.block_id: item.order_index for item in native}
    docling_positions = {item.element_id: item.order_index for item in docling}
    provisional.sort(
        key=lambda record: (
            min(
                (docling_positions[item] for item in record.docling_element_ids),
                default=10**9,
            ),
            min(
                (native_positions[item] for item in record.native_block_ids),
                default=10**9,
            ),
            record.relationship,
            record.native_block_ids,
            record.docling_element_ids,
        )
    )
    records = tuple(
        replace(record, mapping_id=f"P{page_number:04d}-MAP{index:04d}")
        for index, record in enumerate(provisional, start=1)
    )
    return AlignmentResult(records=records)
