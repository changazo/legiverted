from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import orjson

from legiverted.models import (
    BoundingBox,
    DoclingCoverage,
    OCRRegionRecord,
    PageRecord,
    SemanticBlockRecord,
)
from legiverted.reconcile.semantic import (
    DoclingOrderElement,
    ReconciledSemanticDocument,
    reconcile_document,
)


def load_docling_document(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    payload = orjson.loads(path.read_bytes())
    return payload if isinstance(payload, dict) else None


def docling_order_elements(
    document: Mapping[str, Any] | None,
    pages: list[PageRecord],
) -> dict[int, list[DoclingOrderElement]]:
    if document is None:
        return {}
    page_heights = {page.page_number: page.height for page in pages}
    elements: dict[int, list[DoclingOrderElement]] = {}
    per_page_order: dict[int, int] = {}
    # Figures and tables are reconciled in their dedicated canonical layers.
    # Empty visual elements must not count as unresolved reading-order text.
    for collection_name in ("texts",):
        collection = document.get(collection_name, [])
        if not isinstance(collection, list):
            continue
        for collection_index, item in enumerate(collection):
            if not isinstance(item, dict):
                continue
            provenance = item.get("prov")
            if not isinstance(provenance, list):
                continue
            text = str(item.get("text") or item.get("orig") or "")
            if not text.strip():
                continue
            label = str(item.get("label") or collection_name.rstrip("s"))
            element_id = str(item.get("self_ref") or f"#/{collection_name}/{collection_index}")
            for prov in provenance:
                if not isinstance(prov, dict):
                    continue
                page_number_value = prov.get("page_no")
                if page_number_value is None:
                    continue
                try:
                    page_number = int(page_number_value)
                except (TypeError, ValueError):
                    continue
                page_height = page_heights.get(page_number)
                bbox_data = prov.get("bbox")
                bbox: BoundingBox | None = None
                if isinstance(bbox_data, dict) and page_height is not None:
                    left_value = bbox_data.get("l", bbox_data.get("left"))
                    right_value = bbox_data.get("r", bbox_data.get("right"))
                    top_value = bbox_data.get("t", bbox_data.get("top"))
                    bottom_value = bbox_data.get("b", bbox_data.get("bottom"))
                    if (
                        left_value is None
                        or right_value is None
                        or top_value is None
                        or bottom_value is None
                    ):
                        continue
                    try:
                        left = float(left_value)
                        right = float(right_value)
                        top = float(top_value)
                        bottom = float(bottom_value)
                    except (TypeError, ValueError):
                        pass
                    else:
                        origin = str(
                            prov.get("coord_origin", bbox_data.get("coord_origin", "TOPLEFT"))
                        ).upper()
                        if "BOTTOM" in origin:
                            converted_top = page_height - top
                            converted_bottom = page_height - bottom
                            top, bottom = min(converted_top, converted_bottom), max(
                                converted_top, converted_bottom
                            )
                        else:
                            top, bottom = min(top, bottom), max(top, bottom)
                        bbox = BoundingBox(x0=left, y0=top, x1=right, y1=bottom)
                order_index = per_page_order.get(page_number, 0)
                per_page_order[page_number] = order_index + 1
                elements.setdefault(page_number, []).append(
                    DoclingOrderElement(
                        element_id=element_id,
                        page_number=page_number,
                        order_index=order_index,
                        text=text,
                        bbox=bbox,
                        role=label,  # type: ignore[arg-type]
                        confidence=1.0,
                    )
                )
    return elements


def coverage_from_mapping(value: Mapping[str, Any] | None) -> DoclingCoverage | None:
    if value is None:
        return None
    return DoclingCoverage.model_validate(value)


def _semantic_record_from_reconciled(
    page_number: int, semantic_index: int, block: Any
) -> SemanticBlockRecord:
    return SemanticBlockRecord(
        semantic_block_id=f"P{page_number:04d}-S{semantic_index + 1:04d}",
        page_number=page_number,
        semantic_order_index=semantic_index,
        semantic_order_source=block.semantic_order_source,
        semantic_order_confidence=block.semantic_order_confidence,
        physical_order_index=block.physical_order_index,
        role=block.role,
        role_confidence=0.95 if block.docling_element_ids else 0.75,
        text=block.text,
        evidence_block_ids=list(block.evidence_block_ids),
        evidence_bboxes=list(block.evidence_bboxes),
        docling_element_ids=list(block.docling_element_ids),
        excluded_from_chunks=not block.included_in_semantic_chunks,
    )


def _insert_ocr_records(
    page_number: int,
    records: list[SemanticBlockRecord],
    regions: list[OCRRegionRecord],
) -> list[SemanticBlockRecord]:
    combined = list(records)
    for region in regions:
        if region.page_number != page_number or not region.ocr_succeeded or region.low_confidence:
            continue
        insertion = len(combined)
        captions_below = [
            (index, item)
            for index, item in enumerate(combined)
            if item.role == "caption"
            and item.evidence_bboxes
            and item.evidence_bboxes[0].y0 >= region.bbox.y1
        ]
        if captions_below:
            insertion = min(captions_below, key=lambda pair: pair[1].evidence_bboxes[0].y0)[0]
        else:
            for index, item in enumerate(combined):
                if item.evidence_bboxes and item.evidence_bboxes[0].y0 > region.bbox.y0:
                    insertion = index
                    break
        combined.insert(
            insertion,
            SemanticBlockRecord(
                semantic_block_id="pending",
                page_number=page_number,
                semantic_order_index=insertion,
                semantic_order_source="ocr_region",
                semantic_order_confidence=min(0.99, (region.confidence or 0.0) / 100.0),
                role="figure_text",
                role_confidence=0.9,
                text=region.text,
                evidence_bboxes=[region.bbox],
                ocr_region_ids=[region.region_id],
            ),
        )
    for index, record in enumerate(combined):
        record.semantic_order_index = index
        record.semantic_block_id = f"P{page_number:04d}-S{index + 1:04d}"
    return combined


def _link_cross_page_continuations(records: list[SemanticBlockRecord]) -> None:
    by_page: dict[int, list[SemanticBlockRecord]] = {}
    for record in records:
        if not record.excluded_from_chunks and record.role in {"body", "list"}:
            by_page.setdefault(record.page_number, []).append(record)
    for page_number in sorted(by_page):
        current = by_page[page_number]
        following = by_page.get(page_number + 1)
        if not current or not following:
            continue
        left, right = current[-1], following[0]
        if left.text.rstrip().endswith((".", "!", "?", ":")):
            continue
        paragraph_id = left.paragraph_id or f"PAR-{left.page_number:04d}-{left.semantic_order_index + 1:04d}"
        left.paragraph_id = paragraph_id
        right.paragraph_id = paragraph_id
        left.continues_to_next_page = True
        right.continues_from_previous_page = True


def build_semantic_layer(
    pages: list[PageRecord],
    *,
    docling_document: Mapping[str, Any] | None,
    docling_coverage: DoclingCoverage | None,
    ocr_regions: list[OCRRegionRecord],
    minimum_docling_mapping_ratio: float = 0.70,
) -> tuple[list[SemanticBlockRecord], ReconciledSemanticDocument, dict[str, Any]]:
    elements = docling_order_elements(docling_document, pages)
    seen_pages = frozenset(docling_coverage.pages_seen if docling_coverage else [])
    reconciled = reconcile_document(
        pages,
        docling_elements_by_page=elements,
        complete_docling_pages=seen_pages,
        reliable_docling_pages=seen_pages,
        min_docling_mapping_ratio=minimum_docling_mapping_ratio,
    )
    semantic_records: list[SemanticBlockRecord] = []
    report_pages: list[dict[str, Any]] = []
    evidence_lookup = {block.block_id: block for page in pages for block in page.blocks}
    page_lookup = {page.page_number: page for page in pages}
    for reconciled_page in reconciled.pages:
        page_records = [
            _semantic_record_from_reconciled(
                reconciled_page.page_number, index, block
            )
            for index, block in enumerate(reconciled_page.blocks)
        ]
        page_records = _insert_ocr_records(
            reconciled_page.page_number, page_records, ocr_regions
        )
        semantic_records.extend(page_records)
        page = page_lookup[reconciled_page.page_number]
        page.semantic_text = "\n\n".join(
            record.text for record in page_records if not record.excluded_from_chunks and record.text
        )
        included = [record for record in page_records if not record.excluded_from_chunks]
        sources = {record.semantic_order_source for record in included}
        if "docling" in sources:
            page.semantic_order_source = "docling"
        elif sources == {"native_single_column"}:
            page.semantic_order_source = "native_single_column"
        else:
            page.semantic_order_source = "geometric_fallback"
        page.semantic_order_confidence = min(
            (record.semantic_order_confidence for record in included), default=0.0
        )
        if reconciled_page.metrics.column_interleaving_risk:
            page.semantic_order_confidence = min(page.semantic_order_confidence, 0.60)
        page.semantic_block_ids = [record.semantic_block_id for record in included]
        page.excluded_furniture_block_ids = list(reconciled_page.omitted_evidence_block_ids)
        by_evidence = {
            evidence_id: record
            for record in page_records
            for evidence_id in record.evidence_block_ids
        }
        for evidence_id, semantic in by_evidence.items():
            evidence = evidence_lookup.get(evidence_id)
            if evidence is None:
                continue
            evidence.semantic_order_index = semantic.semantic_order_index
            evidence.semantic_order_source = semantic.semantic_order_source
            evidence.semantic_order_confidence = semantic.semantic_order_confidence
            evidence.role = semantic.role
            evidence.role_confidence = semantic.role_confidence
            evidence.excluded_from_semantic = semantic.excluded_from_chunks
            evidence.docling_element_ids = list(semantic.docling_element_ids)
        report_pages.append(
            {
                "page_number": reconciled_page.page_number,
                "semantic_order_source": page.semantic_order_source,
                "semantic_order_confidence": page.semantic_order_confidence,
                "unresolved_evidence_block_ids": list(
                    reconciled_page.unresolved_evidence_block_ids
                ),
                "unresolved_docling_element_ids": list(
                    reconciled_page.unresolved_docling_element_ids
                ),
                "regions": [region.to_dict() for region in reconciled_page.regions],
                "metrics": reconciled_page.metrics.to_dict(),
            }
        )
    _link_cross_page_continuations(semantic_records)
    report = {
        "pages": report_pages,
        "pages_using_docling_order": [
            page.page_number for page in pages if page.semantic_order_source == "docling"
        ],
        "pages_using_geometric_fallback": [
            page.page_number
            for page in pages
            if page.semantic_order_source == "geometric_fallback"
        ],
        "pages_using_native_single_column": [
            page.page_number
            for page in pages
            if page.semantic_order_source == "native_single_column"
        ],
        "pages_flagged_column_interleaving_risk": [
            item["page_number"]
            for item in report_pages
            if item["metrics"]["column_interleaving_risk"]
        ],
        "unresolved_semantic_mappings": sum(
            len(item["unresolved_evidence_block_ids"])
            + len(item["unresolved_docling_element_ids"])
            for item in report_pages
        ),
    }
    return semantic_records, reconciled, report
