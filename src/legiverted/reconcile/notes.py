from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

from legiverted.models import BoundingBox, NoteRecord, SemanticBlockRecord

_MARKER = re.compile(
    r"^\s*([*\u2020\u2021\u00a7\u00b6]|\d{1,3}|[a-z])(?:[.)]|\s)",
    re.IGNORECASE,
)


def _normalized(value: str) -> str:
    return re.sub(r"\W+", " ", value.casefold()).strip()


def _similarity(left: str, right: str) -> float:
    clean_left, clean_right = _normalized(left), _normalized(right)
    if not clean_left or not clean_right:
        return 0.0
    if clean_left in clean_right or clean_right in clean_left:
        return min(len(clean_left), len(clean_right)) / max(len(clean_left), len(clean_right))
    return SequenceMatcher(None, clean_left, clean_right).ratio()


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


def classify_note_text(text: str, *, role: str | None = None, note_type: str = "") -> str:
    value = text.casefold()
    normalized_type = note_type.casefold()
    if role == "affiliation" or any(
        token in normalized_type for token in ("affiliation", "address")
    ):
        return "affiliation"
    if any(token in value for token in ("correspondence", "corresponding author", "email:")):
        return "correspondence"
    if any(
        token in value
        for token in ("contributed equally", "equal contribution", "joint first author")
    ):
        return "equal_contribution"
    if any(token in normalized_type for token in ("author", "editor")):
        return "author_note"
    if any(token in normalized_type for token in ("endnote", "end")):
        return "endnote"
    if role == "footnote" or any(
        token in normalized_type for token in ("footnote", "foot", "bottom")
    ):
        return "scholarly_footnote"
    return "unknown"


def reconcile_notes(
    grobid_notes: list[dict[str, Any]],
    semantic_blocks: list[SemanticBlockRecord],
) -> list[NoteRecord]:
    """Classify and anchor TEI/native notes while retaining unresolved records."""

    candidates = [block for block in semantic_blocks if block.role in {"affiliation", "footnote"}]
    notes: list[NoteRecord] = []
    consumed_semantic_ids: set[str] = set()
    for raw in grobid_notes:
        text = str(raw.get("text") or "").strip()
        if not text:
            continue
        raw_page_number = _raw_page_number(raw)
        raw_bbox = _raw_bbox(raw)
        scored = sorted(
            (
                (_similarity(text, block.text), block.semantic_block_id, block)
                for block in candidates
                if block.semantic_block_id not in consumed_semantic_ids
                and (raw_page_number is None or block.page_number == raw_page_number)
            ),
            key=lambda item: (-item[0], item[1]),
        )
        best_score, _best_id, best = scored[0] if scored else (0.0, "", None)
        matched = best if best is not None and best_score >= 0.58 else None
        if matched is not None:
            consumed_semantic_ids.add(matched.semantic_block_id)
        raw_type = " ".join(str(raw.get(key) or "") for key in ("type", "place", "note_class"))
        note_class = classify_note_text(
            text,
            role=matched.role if matched is not None else None,
            note_type=raw_type,
        )
        marker_match = _MARKER.match(text)
        grobid_id = str(raw.get("grobid_element_id") or raw.get("footnote_id") or "")
        notes.append(
            NoteRecord(
                note_id="pending",
                note_class=note_class,  # type: ignore[arg-type]
                text=text,
                marker=marker_match.group(1) if marker_match else raw.get("marker"),
                page_number=(matched.page_number if matched is not None else raw_page_number),
                bbox=(
                    matched.evidence_bboxes[0] if matched and matched.evidence_bboxes else raw_bbox
                ),
                anchor_semantic_block_id=(matched.semantic_block_id if matched else None),
                evidence_block_ids=(list(matched.evidence_block_ids) if matched else []),
                grobid_element_ids=[grobid_id] if grobid_id else [],
                source="reconciled" if matched else "grobid",
                confidence=min(0.99, 0.55 + 0.44 * best_score) if matched else 0.45,
                unresolved_reason=None if matched else "no_native_note_anchor_above_threshold",
            )
        )

    for block in candidates:
        if block.semantic_block_id in consumed_semantic_ids or not block.text.strip():
            continue
        note_class = classify_note_text(block.text, role=block.role)
        marker_match = _MARKER.match(block.text)
        notes.append(
            NoteRecord(
                note_id="pending",
                note_class=note_class,  # type: ignore[arg-type]
                text=block.text,
                marker=marker_match.group(1) if marker_match else None,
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
