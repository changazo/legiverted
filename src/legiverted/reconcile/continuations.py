from __future__ import annotations

import re
from collections import defaultdict
from itertools import pairwise

from legiverted.models import (
    PageRecord,
    ParagraphAssemblyRecord,
    ParagraphSegmentRecord,
    SemanticBlockRecord,
)

_STRONG_END = re.compile(r"[.!?:][\]\)\}\"'\u2019\u201d]*$")
_CONTINUATION_START = re.compile(r"^(?:[a-z\u00e0-\u00f6\u00f8-\u00ff0-9]|[,;:\)\]])")


def _primary_bbox(record: SemanticBlockRecord):  # type: ignore[no-untyped-def]
    return record.evidence_bboxes[0] if record.evidence_bboxes else None


def _candidate_blocks(
    records: list[SemanticBlockRecord], page_number: int
) -> list[SemanticBlockRecord]:
    return sorted(
        (
            record
            for record in records
            if record.page_number == page_number
            and not record.excluded_from_chunks
            and record.role in {"body", "list", "raster_text"}
        ),
        key=lambda record: record.semantic_order_index,
    )


def _continuation_score(
    left: SemanticBlockRecord,
    right: SemanticBlockRecord,
    left_page: PageRecord,
    right_page: PageRecord,
    right_page_records: list[SemanticBlockRecord],
) -> tuple[float, list[str], list[str]]:
    signals: list[str] = []
    rejections: list[str] = []
    left_text = left.text.rstrip()
    right_text = right.text.lstrip()
    left_bbox = _primary_bbox(left)
    right_bbox = _primary_bbox(right)

    if not left_text or not right_text:
        return 0.0, signals, ["empty_boundary_text"]
    if _STRONG_END.search(left_text):
        return 0.0, signals, ["strong_terminal_punctuation"]

    earlier_next_page = [
        item
        for item in right_page_records
        if item.semantic_order_index < right.semantic_order_index and not item.excluded_from_chunks
    ]
    if any(item.role in {"heading", "title", "caption"} for item in earlier_next_page):
        return 0.0, signals, ["section_or_visual_boundary"]

    score = 0.30
    signals.append("no_strong_terminal_punctuation")
    if left_text.endswith("-"):
        score += 0.20
        signals.append("terminal_hyphen")
    if _CONTINUATION_START.match(right_text):
        score += 0.20
        signals.append("continuation_like_initial")
    else:
        score -= 0.08
        signals.append("uppercase_or_heading_like_initial")

    if left_bbox is not None and right_bbox is not None:
        left_depth = left_bbox.y1 / max(1.0, left_page.height)
        right_depth = right_bbox.y0 / max(1.0, right_page.height)
        if left_depth >= 0.58:
            score += 0.12
            signals.append("left_near_page_end")
        else:
            rejections.append("left_not_near_page_end")
        if right_depth <= 0.42:
            score += 0.12
            signals.append("right_near_page_start")
        else:
            rejections.append("right_not_near_page_start")
        horizontal_delta = abs(left_bbox.x0 - right_bbox.x0) / max(1.0, left_page.width)
        if horizontal_delta <= 0.18:
            score += 0.08
            signals.append("compatible_column_alignment")
        else:
            score -= 0.04
            rejections.append("different_column_alignment")
    else:
        rejections.append("missing_boundary_geometry")

    if left.role == right.role:
        score += 0.04
        signals.append("matching_roles")
    if left.semantic_order_source == right.semantic_order_source == "docling":
        score += 0.04
        signals.append("docling_boundary_agreement")
    return max(0.0, min(1.0, score)), signals, rejections


def build_cross_page_assemblies(
    pages: list[PageRecord],
    records: list[SemanticBlockRecord],
    *,
    minimum_confidence: float = 0.72,
) -> list[ParagraphAssemblyRecord]:
    """Link likely paragraph continuations without changing page-safe chunks."""

    page_by_number = {page.page_number: page for page in pages}
    records_by_page = {
        page.page_number: _candidate_blocks(records, page.page_number) for page in pages
    }
    all_records_by_page = {
        page.page_number: sorted(
            (
                record
                for record in records
                if record.page_number == page.page_number and not record.excluded_from_chunks
            ),
            key=lambda record: record.semantic_order_index,
        )
        for page in pages
    }
    accepted: list[tuple[SemanticBlockRecord, SemanticBlockRecord, float, list[str]]] = []
    ordered_pages = sorted(page_by_number)
    for left_number, right_number in pairwise(ordered_pages):
        if right_number != left_number + 1:
            continue
        left_records = records_by_page[left_number]
        right_records = records_by_page[right_number]
        if not left_records or not right_records:
            continue
        left = left_records[-1]
        right = right_records[0]
        score, signals, _rejections = _continuation_score(
            left,
            right,
            page_by_number[left_number],
            page_by_number[right_number],
            all_records_by_page[right_number],
        )
        if score >= minimum_confidence:
            accepted.append((left, right, score, signals))

    parent: dict[str, str] = {}

    def find(value: str) -> str:
        parent.setdefault(value, value)
        while parent[value] != value:
            parent[value] = parent[parent[value]]
            value = parent[value]
        return value

    def union(left_id: str, right_id: str) -> None:
        left_root, right_root = find(left_id), find(right_id)
        if left_root != right_root:
            parent[max(left_root, right_root)] = min(left_root, right_root)

    edge_by_pair: dict[tuple[str, str], tuple[float, list[str]]] = {}
    record_by_id = {record.semantic_block_id: record for record in records}
    for left, right, score, signals in accepted:
        union(left.semantic_block_id, right.semantic_block_id)
        edge_by_pair[(left.semantic_block_id, right.semantic_block_id)] = (score, signals)

    groups: dict[str, list[SemanticBlockRecord]] = defaultdict(list)
    for semantic_id in parent:
        groups[find(semantic_id)].append(record_by_id[semantic_id])

    assemblies: list[ParagraphAssemblyRecord] = []
    for group_index, group in enumerate(
        sorted(groups.values(), key=lambda items: min(item.semantic_block_id for item in items)),
        start=1,
    ):
        ordered = sorted(group, key=lambda item: (item.page_number, item.semantic_order_index))
        paragraph_id = f"PAR-{ordered[0].page_number:04d}-{group_index:04d}"
        scores: list[float] = []
        assembly_signals: list[str] = []
        transformations: list[str] = []
        assembled = ""
        segments: list[ParagraphSegmentRecord] = []
        for index, record in enumerate(ordered):
            text = record.text.strip()
            start = len(assembled)
            if index:
                previous = ordered[index - 1]
                edge_score, edge_signals = edge_by_pair[
                    (previous.semantic_block_id, record.semantic_block_id)
                ]
                scores.append(edge_score)
                assembly_signals.extend(edge_signals)
                if assembled.endswith("-") and text[:1].islower():
                    assembled = assembled[:-1] + text
                    transformations.append("dehyphenated_cross_page_boundary")
                    start = max(0, len(assembled) - len(text))
                else:
                    assembled += " " + text
                    start = len(assembled) - len(text)
            else:
                assembled = text
            end = start + len(text)
            segments.append(
                ParagraphSegmentRecord(
                    page_number=record.page_number,
                    semantic_block_id=record.semantic_block_id,
                    evidence_block_ids=list(record.evidence_block_ids),
                    bboxes=list(record.evidence_bboxes),
                    text=record.text,
                    source_char_start=start,
                    source_char_end=end,
                )
            )
            record.paragraph_id = paragraph_id
            record.continues_from_previous_page = index > 0
            record.continues_to_next_page = index < len(ordered) - 1
            record.continuation_confidence = min(scores) if scores else None
            record.continuation_source = "deterministic_cross_page"
            record.continuation_signals = sorted(set(assembly_signals))

        confidence = min(scores) if scores else 1.0
        for record in ordered:
            record.continuation_confidence = confidence
            record.continuation_signals = sorted(set(assembly_signals))
        assemblies.append(
            ParagraphAssemblyRecord(
                paragraph_id=paragraph_id,
                page_numbers=sorted({record.page_number for record in ordered}),
                segments=segments,
                text=assembled,
                confidence=confidence,
                signals=sorted(set(assembly_signals)),
                transformations=sorted(set(transformations)),
            )
        )
    return assemblies
