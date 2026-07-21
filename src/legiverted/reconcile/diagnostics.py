from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from itertools import pairwise
from typing import Any

from legiverted.models import (
    OrderDiagnosticRecord,
    PageRecord,
    SemanticBlockRecord,
    SemanticMappingRecord,
)

_AUXILIARY_TRANSITION_ROLES = frozenset(
    {
        "author",
        "byline",
        "affiliation",
        "caption",
        "table_text",
        "figure_text",
        "footnote",
        "header",
        "footer",
        "page_number",
        "sidebar",
        "stamp",
        "advertisement",
    }
)


def _column_side(
    record: SemanticBlockRecord,
    page: PageRecord,
    *,
    split_x: float | None = None,
) -> str | None:
    if not record.evidence_bboxes:
        return None
    bbox = record.evidence_bboxes[0]
    if (bbox.x1 - bbox.x0) >= page.width * 0.68:
        return "full_width"
    center = (bbox.x0 + bbox.x1) / 2
    return "left" if center < (split_x or page.width / 2) else "right"


def _region_sequences(
    ordered: list[SemanticBlockRecord],
    page: PageRecord,
    report_page: Mapping[str, Any],
) -> list[tuple[str, list[tuple[SemanticBlockRecord, str]]]]:
    """Return column-side sequences scoped to detected vertical regions."""

    raw_regions = report_page.get("regions", [])
    if not isinstance(raw_regions, list):
        return []
    sequences: list[tuple[str, list[tuple[SemanticBlockRecord, str]]]] = []
    for raw_region in raw_regions:
        if not isinstance(raw_region, Mapping) or int(raw_region.get("column_count", 1)) < 2:
            continue
        raw_ids = raw_region.get("block_ids", [])
        if not isinstance(raw_ids, list):
            continue
        evidence_ids = {str(value) for value in raw_ids}
        try:
            split_x = float(raw_region["split_x"])
        except (KeyError, TypeError, ValueError):
            split_x = page.width / 2
        region_id = str(raw_region.get("region_id") or f"P{page.page_number:04d}-REGION")
        current: list[tuple[SemanticBlockRecord, str]] = []
        for block in ordered:
            if not evidence_ids.intersection(block.evidence_block_ids):
                continue
            # Auxiliary material is commonly deferred independently from body
            # columns.  Treat it as a local sequence boundary so a footnote or
            # caption after the right column cannot manufacture a body-column
            # re-entry warning.
            if block.role in _AUXILIARY_TRANSITION_ROLES:
                if current:
                    sequences.append((region_id, current))
                    current = []
                continue
            side = _column_side(block, page, split_x=split_x)
            if side in {None, "full_width"}:
                if current:
                    sequences.append((region_id, current))
                    current = []
                continue
            assert side in {"left", "right"}
            current.append((block, side))
        if current:
            sequences.append((region_id, current))
    return sequences


def _report_pages(report: Mapping[str, Any] | None) -> dict[int, Mapping[str, Any]]:
    if report is None:
        return {}
    raw_pages = report.get("pages", [])
    if not isinstance(raw_pages, list):
        return {}
    result: dict[int, Mapping[str, Any]] = {}
    for row in raw_pages:
        if not isinstance(row, Mapping):
            continue
        try:
            result[int(row.get("page_number", 0))] = row
        except (TypeError, ValueError):
            continue
    return result


def build_order_diagnostics(
    pages: list[PageRecord],
    semantic_blocks: list[SemanticBlockRecord],
    mappings: Iterable[SemanticMappingRecord],
    semantic_report: Mapping[str, Any] | None,
    *,
    minimum_page_confidence: float,
) -> list[OrderDiagnosticRecord]:
    """Produce concrete, page-local explanations for semantic-order uncertainty."""

    diagnostics: list[OrderDiagnosticRecord] = []
    mappings_by_page: dict[int, list[SemanticMappingRecord]] = defaultdict(list)
    for mapping in mappings:
        mappings_by_page[mapping.page_number].append(mapping)
    blocks_by_page: dict[int, list[SemanticBlockRecord]] = defaultdict(list)
    for block in semantic_blocks:
        if not block.excluded_from_chunks:
            blocks_by_page[block.page_number].append(block)
    report_by_page = _report_pages(semantic_report)

    for page in pages:
        report_page = report_by_page.get(page.page_number, {})
        report_metrics = report_page.get("metrics", {})
        detected_columns = (
            int(report_metrics.get("detected_column_count", 1))
            if isinstance(report_metrics, Mapping)
            else 1
        )
        report_risk = bool(
            isinstance(report_metrics, Mapping)
            and report_metrics.get("column_interleaving_risk", False)
        )
        report_reliable = bool(
            isinstance(report_metrics, Mapping)
            and report_metrics.get("semantic_order_reliable", False)
        )
        try:
            low_confidence_block_count = int(
                report_metrics.get("low_confidence_block_count", 0)
                if isinstance(report_metrics, Mapping)
                else 0
            )
        except (TypeError, ValueError):
            low_confidence_block_count = 0
        page_mappings = mappings_by_page.get(page.page_number, [])
        unresolved = [mapping for mapping in page_mappings if mapping.status != "matched"]
        retrieval_evidence_ids = {
            evidence_id
            for block in blocks_by_page.get(page.page_number, [])
            for evidence_id in block.evidence_block_ids
        }
        unresolved_native_retrieval = [
            mapping
            for mapping in unresolved
            if mapping.relation == "unresolved_native"
            and retrieval_evidence_ids.intersection(mapping.evidence_block_ids)
        ]
        unresolved_for_order = sorted(
            (
                unresolved_native_retrieval
                if detected_columns > 1 and (report_risk or not report_reliable)
                else []
            ),
            key=lambda item: item.mapping_id,
        )
        if unresolved_for_order:
            reasons = sorted({mapping.reason for mapping in unresolved_for_order if mapping.reason})
            diagnostics.append(
                OrderDiagnosticRecord(
                    diagnostic_id=f"OD-P{page.page_number:04d}-{len(diagnostics) + 1:04d}",
                    page_number=page.page_number,
                    code="UNRESOLVED_SEMANTIC_MAPPING",
                    related_mapping_ids=[mapping.mapping_id for mapping in unresolved_for_order],
                    confidence=(
                        sum(mapping.confidence for mapping in unresolved_for_order)
                        / len(unresolved_for_order)
                    ),
                    reason=(
                        f"{len(unresolved_for_order)} retrieval evidence block(s) remain "
                        "unresolved while the multi-column order is ambiguous "
                        f"({', '.join(reasons) or 'no reason'})."
                    ),
                )
            )

        page_confidence = page.semantic_order_confidence or 0.0
        if page_confidence < minimum_page_confidence or low_confidence_block_count > 0:
            if page_confidence < minimum_page_confidence:
                reason = (
                    f"Page semantic-order confidence {page_confidence:.3f} is below "
                    f"the configured threshold {minimum_page_confidence:.3f}."
                )
            else:
                reason = (
                    f"Page aggregate semantic-order confidence {page_confidence:.3f} meets "
                    f"the configured threshold {minimum_page_confidence:.3f}, but "
                    f"{low_confidence_block_count} retrieval block(s) remain below it."
                )
            diagnostics.append(
                OrderDiagnosticRecord(
                    diagnostic_id=f"OD-P{page.page_number:04d}-{len(diagnostics) + 1:04d}",
                    page_number=page.page_number,
                    code="LOW_PAGE_ORDER_CONFIDENCE",
                    confidence=page_confidence,
                    reason=reason,
                )
            )

        ordered = sorted(
            blocks_by_page.get(page.page_number, []),
            key=lambda block: block.semantic_order_index,
        )
        for region_id, column_items in _region_sequences(ordered, page, report_page):
            transitions = [
                (left, right, left_side, right_side)
                for (left, left_side), (right, right_side) in pairwise(column_items)
                if left_side != right_side
            ]
            suspicious = [
                transition
                for transition_index, transition in enumerate(transitions)
                if transition_index > 0 or (transition[2], transition[3]) != ("left", "right")
            ]
            for transition_index, (left, right, left_side, right_side) in enumerate(
                suspicious,
                start=1,
            ):
                diagnostics.append(
                    OrderDiagnosticRecord(
                        diagnostic_id=(f"OD-P{page.page_number:04d}-{len(diagnostics) + 1:04d}"),
                        page_number=page.page_number,
                        code="SUSPICIOUS_COLUMN_TRANSITION",
                        region_id=region_id,
                        from_semantic_block_id=left.semantic_block_id,
                        to_semantic_block_id=right.semantic_block_id,
                        observed_transition=f"{left_side}_to_{right_side}",
                        expected_transition="complete_current_column_before_switching",
                        confidence=max(0.0, 1.0 - 0.15 * transition_index),
                        reason=(
                            "More than one left/right transition remains in the semantic sequence "
                            "within one detected vertical region, or the first switch runs "
                            "from the right column back to the left."
                        ),
                    )
                )
    for index, diagnostic in enumerate(diagnostics, start=1):
        diagnostic.diagnostic_id = f"OD-{index:06d}"
    return diagnostics
