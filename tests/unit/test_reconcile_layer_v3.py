from __future__ import annotations

from legiverted.models import BoundingBox, DoclingCoverage, PageRecord, TextBlock
from legiverted.reconcile.layer import build_semantic_layer, docling_order_elements


def _page(number: int) -> PageRecord:
    return PageRecord(
        page_index=number - 1,
        page_number=number,
        width=600,
        height=800,
        raw_text="",
        normalized_text="",
        character_count=0,
    )


def test_docling_multibox_provenance_is_one_page_local_element() -> None:
    document = {
        "texts": [
            {
                "self_ref": "#/texts/7",
                "label": "text",
                "text": "One wrapped semantic paragraph.",
                "prov": [
                    {
                        "page_no": 1,
                        "bbox": {"l": 72, "t": 100, "r": 300, "b": 120},
                    },
                    {
                        "page_no": 1,
                        "bbox": {"l": 72, "t": 124, "r": 420, "b": 148},
                    },
                ],
            }
        ]
    }

    elements = docling_order_elements(document, [_page(1)])

    assert len(elements[1]) == 1
    element = elements[1][0]
    assert element.element_id == "#/texts/7"
    assert element.text == "One wrapped semantic paragraph."
    assert element.bbox is not None
    assert element.bbox.as_list() == [72.0, 100.0, 420.0, 148.0]


def test_docling_cross_page_provenance_remains_page_scoped() -> None:
    document = {
        "texts": [
            {
                "self_ref": "#/texts/9",
                "text": "Cross-page item",
                "prov": [
                    {"page_no": 1, "bbox": {"l": 72, "t": 700, "r": 500, "b": 740}},
                    {"page_no": 2, "bbox": {"l": 72, "t": 70, "r": 500, "b": 100}},
                ],
            }
        ]
    }

    elements = docling_order_elements(document, [_page(1), _page(2)])

    assert [item.element_id for item in elements[1]] == ["#/texts/9"]
    assert [item.element_id for item in elements[2]] == ["#/texts/9"]
    assert elements[1][0].page_number == 1
    assert elements[2][0].page_number == 2


def test_report_counts_all_persisted_unresolved_mapping_records() -> None:
    body_box = BoundingBox(x0=60, y0=100, x1=540, y1=180)
    stamp_box = BoundingBox(x0=4, y0=220, x1=24, y1=600)
    body = TextBlock(
        block_id="P0001-B0001",
        page_number=1,
        block_index=1,
        bbox=body_box,
        text="Mapped scholarly body text.",
    )
    stamp = TextBlock(
        block_id="P0001-B0002",
        page_number=1,
        block_index=2,
        bbox=stamp_box,
        text="arXiv:1234.5678",
    )
    source_page = _page(1)
    source_page.blocks = [body, stamp]
    document = {
        "texts": [
            {
                "self_ref": "#/texts/0",
                "label": "text",
                "text": body.text,
                "prov": [
                    {
                        "page_no": 1,
                        "bbox": {"l": 60, "t": 100, "r": 540, "b": 180},
                    }
                ],
            }
        ]
    }
    coverage = DoclingCoverage(
        physical_page_count=1,
        requested_pages=[1],
        requested_range=[1, 1],
        requested_page_count=1,
        pages_seen=[1],
        coverage_ratio=1.0,
        page_coverage_complete=True,
        complete=True,
        reliable_pages=[1],
    )

    _records, _reconciled, report = build_semantic_layer(
        [source_page],
        docling_document=document,
        docling_coverage=coverage,
        ocr_regions=[],
    )

    unresolved = [record for record in report["mapping_records"] if record["status"] != "matched"]
    assert len(unresolved) == 1
    assert unresolved[0]["evidence_block_ids"] == ["P0001-B0002"]
    assert report["unresolved_semantic_mappings"] == len(unresolved)
