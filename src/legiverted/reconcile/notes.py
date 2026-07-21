from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from legiverted.models import BoundingBox, NoteRecord, SemanticBlockRecord

_MARKER = re.compile(
    r"^\s*([*\u2020\u2021\u00a7\u00b6]|\d{1,3}|[a-z])(?:[.)]|\s)",
    re.IGNORECASE,
)
_NATIVE_NOTE_ROLES = {"affiliation", "footnote"}


@dataclass(frozen=True)
class _CandidateScore:
    block: SemanticBlockRecord
    text: float
    geometry: float
    role: float
    total: float
    marker_conflict: bool


def _normalized(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    normalized = re.sub(r"(?<=\d)(?=[A-Z])", " ", normalized)
    normalized = normalized.casefold()
    normalized = re.sub(r"(?<=\w)-\s+(?=\w)", "", normalized)
    return re.sub(r"[^\w@]+", " ", normalized, flags=re.UNICODE).strip()


def _marker(value: str, explicit: object = None) -> str | None:
    if explicit is not None and str(explicit).strip():
        return str(explicit).strip()
    match = _MARKER.match(value)
    return match.group(1).casefold() if match else None


def _contains_marker(value: str, marker: str) -> bool:
    escaped = re.escape(marker)
    if marker.isdigit():
        return bool(
            re.search(
                rf"(?<!\d){escaped}(?=(?:[.)]\s*|\s+[A-Z]|[A-Z]))",
                unicodedata.normalize("NFKC", value),
            )
        )
    return bool(re.search(rf"(?:^|\s){escaped}(?=\s|[A-Z])", value))


def _canonical_tokens(value: str) -> list[str]:
    """Normalize duplicated GROBID affiliation renderings to one token sequence."""

    tokens = _normalized(value).split()
    if len(tokens) < 6:
        return tokens
    for split in range(3, len(tokens) - 2):
        left = tokens[:split]
        right = tokens[split:]
        left_body = left[1:] if left[0].isdigit() else left
        if len(left_body) < 3 or len(right) < 3:
            continue
        length_ratio = len(left_body) / len(right)
        if not 0.65 <= length_ratio <= 1.55:
            continue
        left_counts, right_counts = Counter(left_body), Counter(right)
        overlap = sum(min(count, right_counts[token]) for token, count in left_counts.items())
        token_f1 = 2 * overlap / (len(left_body) + len(right))
        if token_f1 >= 0.88:
            return left
    return tokens


def _similarity(left: str, right: str) -> float:
    left_tokens = _canonical_tokens(left)
    right_tokens = _canonical_tokens(right)
    if not left_tokens or not right_tokens:
        return 0.0
    clean_left, clean_right = " ".join(left_tokens), " ".join(right_tokens)
    sequence = SequenceMatcher(None, clean_left, clean_right).ratio()
    left_counts, right_counts = Counter(left_tokens), Counter(right_tokens)
    overlap = sum(min(count, right_counts[token]) for token, count in left_counts.items())
    token_f1 = 2 * overlap / (len(left_tokens) + len(right_tokens))
    left_coverage = overlap / len(left_tokens)
    right_coverage = overlap / len(right_tokens)
    informative = min(len(left_tokens), len(right_tokens))
    containment = max(left_coverage, right_coverage)
    if informative < 2:
        containment *= 0.55
    elif informative == 2:
        containment *= 0.82
    else:
        containment *= min(0.98, 0.86 + 0.015 * informative)
    return min(1.0, max(sequence, token_f1, containment))


def _raw_page_number(raw: dict[str, Any]) -> int | None:
    try:
        return int(raw["page_number"]) if raw.get("page_number") is not None else None
    except (TypeError, ValueError):
        return None


def _raw_bbox(raw: dict[str, Any]) -> BoundingBox | None:
    value = raw.get("bbox")
    if not isinstance(value, list) or len(value) != 4:
        return None
    try:
        return BoundingBox(x0=value[0], y0=value[1], x1=value[2], y1=value[3])
    except (TypeError, ValueError):
        return None


def _bbox_area(value: BoundingBox) -> float:
    return max(0.0, value.x1 - value.x0) * max(0.0, value.y1 - value.y0)


def _bbox_intersection(left: BoundingBox, right: BoundingBox) -> float:
    width = max(0.0, min(left.x1, right.x1) - max(left.x0, right.x0))
    height = max(0.0, min(left.y1, right.y1) - max(left.y0, right.y0))
    return width * height


def _geometry_score(raw_bbox: BoundingBox | None, block: SemanticBlockRecord) -> float:
    if raw_bbox is None:
        return 0.0
    raw_area = _bbox_area(raw_bbox)
    if raw_area <= 0:
        return 0.0
    best = 0.0
    for candidate in block.evidence_bboxes:
        intersection = _bbox_intersection(raw_bbox, candidate)
        if intersection <= 0:
            continue
        raw_containment = intersection / raw_area
        candidate_area = _bbox_area(candidate)
        union = raw_area + candidate_area - intersection
        iou = intersection / union if union > 0 else 0.0
        best = max(best, raw_containment, iou)
    return best


def classify_note_text(text: str, *, role: str | None = None, note_type: str = "") -> str:
    value = _normalized(text)
    normalized_type = _normalized(note_type)
    if role == "affiliation" or any(
        token in normalized_type for token in ("affiliation", "address")
    ):
        return "affiliation"
    if (
        any(
            token in value
            for token in (
                "correspondence",
                "corresponding author",
                "corresponding authors",
                "email ",
                "e mail ",
            )
        )
        or "@" in value
    ):
        return "correspondence"
    if any(
        token in value
        for token in (
            "contributed equally",
            "equal contribution",
            "equally contributed",
            "joint first author",
        )
    ):
        return "equal_contribution"
    if any(
        token in value
        for token in (
            "present address",
            "current address",
            "now at ",
            "on leave from",
            "deceased",
        )
    ):
        return "author_note"
    if any(token in normalized_type for token in ("author", "editor")):
        return "author_note"
    if any(token in normalized_type for token in ("endnote", "end")):
        return "endnote"
    if role == "footnote" or any(
        token in normalized_type for token in ("footnote", "foot", "bottom")
    ):
        return "scholarly_footnote"
    return "unknown"


def _role_score(raw_class: str, role: str) -> float:
    if raw_class == "affiliation":
        return 1.0 if role == "affiliation" else 0.0
    if raw_class in {"author_note", "correspondence", "equal_contribution"}:
        if role == "affiliation":
            return 0.9
        return 0.65 if role == "footnote" else 0.0
    if raw_class in {"scholarly_footnote", "endnote"}:
        return 1.0 if role == "footnote" else 0.0
    return 0.45 if role in _NATIVE_NOTE_ROLES else 0.0


def _score_candidate(
    raw: dict[str, Any],
    text: str,
    raw_type: str,
    raw_bbox: BoundingBox | None,
    block: SemanticBlockRecord,
) -> _CandidateScore:
    text_score = _similarity(text, block.text)
    geometry = _geometry_score(raw_bbox, block)
    role = _role_score(classify_note_text(text, note_type=raw_type), block.role)
    raw_marker = _marker(text, raw.get("marker"))
    block_marker = _marker(block.text)
    block_contains_raw_marker = bool(raw_marker and _contains_marker(block.text, raw_marker))
    marker_conflict = bool(
        raw_marker and block_marker and raw_marker != block_marker and not block_contains_raw_marker
    )
    if raw_bbox is None:
        total = 0.86 * text_score + 0.14 * role
    else:
        total = 0.68 * text_score + 0.22 * geometry + 0.10 * role
    if raw_marker and block_marker:
        total += 0.04 if raw_marker == block_marker or block_contains_raw_marker else -0.12
    return _CandidateScore(
        block=block,
        text=text_score,
        geometry=geometry,
        role=role,
        total=max(0.0, min(1.0, total)),
        marker_conflict=marker_conflict,
    )


def _acceptable_match(
    score: _CandidateScore,
    text: str,
    raw_page_number: int | None,
    raw_bbox: BoundingBox | None,
) -> bool:
    if score.marker_conflict:
        return False
    informative_tokens = len(_canonical_tokens(text))
    preferred_role = score.block.role in _NATIVE_NOTE_ROLES
    if informative_tokens <= 2:
        return bool(
            raw_page_number is not None
            and raw_bbox is not None
            and score.geometry >= 0.70
            and score.text >= 0.75
            and preferred_role
        )
    if not preferred_role:
        return bool(
            raw_page_number is not None
            and raw_bbox is not None
            and score.geometry >= 0.60
            and score.text >= 0.72
        )
    if score.text >= 0.90:
        return True
    if raw_bbox is not None and score.geometry >= 0.55 and score.text >= 0.42:
        return score.total >= 0.58
    return score.text >= 0.64 and score.role >= 0.65 and score.total >= 0.65


def _coalesce_grobid_notes(grobid_notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge only normalized duplicates and preserve all GROBID element IDs."""

    groups: list[dict[str, Any]] = []
    for source in grobid_notes:
        text = str(source.get("text") or "").strip()
        if not text:
            continue
        normalized = " ".join(_canonical_tokens(text))
        page = _raw_page_number(source)
        note_type = _normalized(
            " ".join(str(source.get(key) or "") for key in ("type", "place", "note_class"))
        )
        identifier = str(source.get("grobid_element_id") or source.get("footnote_id") or "")
        duplicate = next(
            (
                group
                for group in groups
                if group["_normalized_text"] == normalized
                and group["_normalized_type"] == note_type
                and (group["_page_number"] is None or page is None or group["_page_number"] == page)
            ),
            None,
        )
        if duplicate is None:
            raw = dict(source)
            raw["_normalized_text"] = normalized
            raw["_normalized_type"] = note_type
            raw["_page_number"] = page
            raw["_grobid_element_ids"] = [identifier] if identifier else []
            groups.append(raw)
            continue
        if len(text) > len(str(duplicate.get("text") or "")):
            duplicate["text"] = text
        if duplicate.get("page_number") is None and source.get("page_number") is not None:
            duplicate["page_number"] = source["page_number"]
            duplicate["_page_number"] = page
        if duplicate.get("bbox") is None and source.get("bbox") is not None:
            duplicate["bbox"] = source["bbox"]
        if identifier:
            duplicate["_grobid_element_ids"] = sorted(
                {*duplicate["_grobid_element_ids"], identifier}
            )
    return groups


def _matched_bbox(
    raw_bbox: BoundingBox | None,
    matched: SemanticBlockRecord,
) -> BoundingBox | None:
    if raw_bbox is not None and _geometry_score(raw_bbox, matched) > 0:
        return raw_bbox
    return matched.evidence_bboxes[0] if matched.evidence_bboxes else raw_bbox


def reconcile_notes(
    grobid_notes: list[dict[str, Any]],
    semantic_blocks: list[SemanticBlockRecord],
) -> list[NoteRecord]:
    """Classify and anchor TEI/native notes while retaining unresolved records."""

    native_candidates = [block for block in semantic_blocks if block.role in _NATIVE_NOTE_ROLES]
    searchable_blocks = [block for block in semantic_blocks if block.text.strip()]
    notes: list[NoteRecord] = []
    consumed_semantic_ids: set[str] = set()
    for raw in _coalesce_grobid_notes(grobid_notes):
        text = str(raw.get("text") or "").strip()
        raw_page_number = _raw_page_number(raw)
        raw_bbox = _raw_bbox(raw)
        raw_type = " ".join(str(raw.get(key) or "") for key in ("type", "place", "note_class"))
        scored = sorted(
            (
                _score_candidate(raw, text, raw_type, raw_bbox, block)
                for block in searchable_blocks
                if raw_page_number is None or block.page_number == raw_page_number
            ),
            key=lambda item: (-item.total, -item.text, item.block.semantic_block_id),
        )
        best = scored[0] if scored else None
        matched_score = (
            best
            if best is not None and _acceptable_match(best, text, raw_page_number, raw_bbox)
            else None
        )
        matched = matched_score.block if matched_score is not None else None
        if matched is not None:
            # A semantic block can legitimately contain several individually
            # coordinated affiliations or footnotes. Reuse requires each raw
            # record to independently pass the conservative acceptance gate.
            consumed_semantic_ids.add(matched.semantic_block_id)
        note_class = classify_note_text(
            text,
            role=matched.role if matched is not None else None,
            note_type=raw_type,
        )
        grobid_ids = list(raw.get("_grobid_element_ids") or [])
        marker = _marker(text, raw.get("marker"))
        notes.append(
            NoteRecord(
                note_id="pending",
                note_class=note_class,  # type: ignore[arg-type]
                text=text,
                marker=marker,
                page_number=(matched.page_number if matched is not None else raw_page_number),
                bbox=(_matched_bbox(raw_bbox, matched) if matched is not None else raw_bbox),
                anchor_semantic_block_id=(matched.semantic_block_id if matched else None),
                evidence_block_ids=(list(matched.evidence_block_ids) if matched else []),
                grobid_element_ids=grobid_ids,
                source="reconciled" if matched else "grobid",
                confidence=(
                    min(0.99, 0.48 + 0.50 * matched_score.total)
                    if matched_score is not None
                    else 0.40
                ),
                unresolved_reason=(None if matched else "no_native_note_anchor_above_threshold"),
            )
        )

    for block in native_candidates:
        if block.semantic_block_id in consumed_semantic_ids or not block.text.strip():
            continue
        note_class = classify_note_text(block.text, role=block.role)
        notes.append(
            NoteRecord(
                note_id="pending",
                note_class=note_class,  # type: ignore[arg-type]
                text=block.text,
                marker=_marker(block.text),
                page_number=block.page_number,
                bbox=block.evidence_bboxes[0] if block.evidence_bboxes else None,
                anchor_semantic_block_id=block.semantic_block_id,
                evidence_block_ids=list(block.evidence_block_ids),
                source="native",
                confidence=max(0.55, block.role_confidence),
            )
        )

    notes.sort(
        key=lambda note: (
            note.page_number or 0,
            note.bbox.y0 if note.bbox else 0.0,
            note.anchor_semantic_block_id or "",
            note.text,
        )
    )
    for index, note in enumerate(notes, start=1):
        note.note_id = f"NOTE-{index:05d}"
    return notes
