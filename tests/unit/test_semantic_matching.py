from __future__ import annotations

from legiverted.models import BoundingBox, TextBlock
from legiverted.reconcile.matching import (
    DoclingAlignmentItem,
    NativeAlignmentItem,
    align_docling_to_native,
)
from legiverted.reconcile.semantic import DoclingOrderElement, reconcile_page


def bbox(x0: float, y0: float, x1: float, y1: float) -> BoundingBox:
    return BoundingBox(x0=x0, y0=y0, x1=x1, y1=y1)


def native(
    block_id: str,
    order_index: int,
    text: str,
    box: BoundingBox,
) -> NativeAlignmentItem:
    return NativeAlignmentItem(
        block_id=block_id,
        order_index=order_index,
        text=text,
        bbox=box,
        role="body",
    )


def docling(
    element_id: str,
    order_index: int,
    text: str,
    box: BoundingBox | None,
) -> DoclingAlignmentItem:
    return DoclingAlignmentItem(
        element_id=element_id,
        order_index=order_index,
        text=text,
        bbox=box,
        role="body",
    )


def align(
    native_items: list[NativeAlignmentItem],
    docling_items: list[DoclingAlignmentItem],
):
    return align_docling_to_native(
        native_items,
        docling_items,
        page_number=1,
        page_width=600,
        page_height=800,
    )


def test_alignment_records_explicit_one_to_many_relation_and_components() -> None:
    result = align(
        [
            native(
                "P0001-B0001",
                0,
                "First semantic paragraph. Second semantic paragraph.",
                bbox(50, 100, 550, 190),
            )
        ],
        [
            docling(
                "#/texts/first",
                0,
                "First semantic paragraph.",
                bbox(50, 100, 550, 140),
            ),
            docling(
                "#/texts/second",
                1,
                "Second semantic paragraph.",
                bbox(50, 145, 550, 190),
            ),
        ],
    )

    assert len(result.records) == 1
    mapping = result.records[0]
    assert mapping.mapping_id == "P0001-MAP0001"
    assert mapping.relationship == "one_to_many"
    assert mapping.native_block_ids == ("P0001-B0001",)
    assert mapping.docling_element_ids == ("#/texts/first", "#/texts/second")
    assert mapping.scores.text == 1.0
    assert mapping.scores.bbox == 1.0
    assert mapping.scores.role == 1.0
    assert 0.0 <= mapping.scores.sequence <= 1.0
    assert 0.0 <= mapping.scores.total <= 1.0


def test_alignment_records_explicit_many_to_one_relation() -> None:
    result = align(
        [
            native(
                "P0001-B0001",
                0,
                "First semantic paragraph.",
                bbox(50, 100, 550, 140),
            ),
            native(
                "P0001-B0002",
                1,
                "Second semantic paragraph.",
                bbox(50, 145, 550, 190),
            ),
        ],
        [
            docling(
                "#/texts/combined",
                0,
                "First semantic paragraph. Second semantic paragraph.",
                bbox(50, 100, 550, 190),
            )
        ],
    )

    assert len(result.records) == 1
    mapping = result.records[0]
    assert mapping.relationship == "many_to_one"
    assert mapping.native_block_ids == ("P0001-B0001", "P0001-B0002")
    assert mapping.docling_element_ids == ("#/texts/combined",)


def test_alignment_reconciles_large_spatial_fragment_group_losslessly() -> None:
    words = [
        "deterministic",
        "vector",
        "text",
        "preserves",
        "exact",
        "local",
        "citation",
        "provenance",
    ]
    fragments = [
        docling(
            f"#/texts/{index}",
            index,
            word,
            bbox(50 + index * 28, 100, 76 + index * 28, 120),
        )
        for index, word in enumerate(words)
    ]
    # Exercise the path beyond the ordinary adjacent-window limit of three.
    native_text = " ".join(words)
    result = align(
        [native("P0001-B0001", 0, native_text, bbox(45, 95, 300, 150))],
        fragments,
    )

    assert len(result.records) == 1
    mapping = result.records[0]
    assert mapping.relationship == "one_to_many"
    assert len(mapping.docling_element_ids) == len(fragments)
    assert mapping.scores.text == 1.0
    assert mapping.reason == "spatial_fragment_group_text_conserved"


def test_spatial_fragment_group_rejects_extra_text_inside_same_box() -> None:
    result = align(
        [
            native(
                "P0001-B0001",
                0,
                "Exact native sentence.",
                bbox(50, 100, 550, 180),
            )
        ],
        [
            docling("#/texts/anchor", 0, "Exact native sentence.", bbox(50, 100, 550, 140)),
            docling("#/texts/unrelated", 1, "Unrelated label", bbox(60, 150, 150, 170)),
        ],
    )

    matched = result.matched_records
    assert len(matched) == 1
    assert matched[0].relationship == "one_to_one"
    assert matched[0].docling_element_ids == ("#/texts/anchor",)
    unresolved = [record for record in result.records if record.status == "unresolved"]
    assert len(unresolved) == 1
    assert unresolved[0].docling_element_ids == ("#/texts/unrelated",)


def test_global_alignment_does_not_reuse_candidate_for_repeated_text() -> None:
    result = align(
        [
            native(
                "P0001-B0001",
                0,
                "Repeated paragraph.",
                bbox(50, 100, 550, 140),
            ),
            native(
                "P0001-B0002",
                1,
                "Repeated paragraph.",
                bbox(50, 150, 550, 190),
            ),
        ],
        [docling("#/texts/only", 0, "Repeated paragraph.", None)],
    )

    matched = result.matched_records
    assert len(matched) == 1
    assert matched[0].relationship == "one_to_one"
    assert matched[0].native_block_ids == ("P0001-B0001",)
    unresolved = next(
        record for record in result.records if record.relationship == "unresolved_native"
    )
    assert unresolved.native_block_ids == ("P0001-B0002",)
    assert unresolved.reason == "conflict_with_higher_scoring_mapping"
    assert unresolved.scores.text == 1.0


def test_alignment_is_stable_when_input_collections_are_reversed() -> None:
    native_items = [
        native("P0001-B0001", 0, "Same text.", bbox(50, 100, 250, 140)),
        native("P0001-B0002", 1, "Same text.", bbox(350, 100, 550, 140)),
    ]
    docling_items = [
        docling("#/texts/one", 0, "Same text.", None),
        docling("#/texts/two", 1, "Same text.", None),
    ]

    forward = align(native_items, docling_items)
    reversed_input = align(list(reversed(native_items)), list(reversed(docling_items)))

    assert [record.to_dict() for record in forward.records] == [
        record.to_dict() for record in reversed_input.records
    ]
    assert [record.native_block_ids for record in forward.matched_records] == [
        ("P0001-B0001",),
        ("P0001-B0002",),
    ]
    assert [record.docling_element_ids for record in forward.matched_records] == [
        ("#/texts/one",),
        ("#/texts/two",),
    ]


def test_unresolved_records_distinguish_no_candidate_from_assignment_conflict() -> None:
    result = align(
        [
            native("P0001-B0001", 0, "Matched text.", bbox(50, 100, 550, 140)),
            native("P0001-B0002", 1, "No native match.", bbox(50, 500, 250, 540)),
        ],
        [
            docling("#/texts/matched", 0, "Matched text.", bbox(50, 100, 550, 140)),
            docling("#/texts/missing", 1, "No Docling match.", bbox(350, 600, 550, 640)),
        ],
    )

    unresolved_native = next(
        record for record in result.records if record.relationship == "unresolved_native"
    )
    unresolved_docling = next(
        record for record in result.records if record.relationship == "unresolved_docling"
    )
    assert unresolved_native.reason == "no_plausible_candidate"
    assert unresolved_docling.reason == "no_plausible_candidate"
    assert unresolved_native.scores.total == 0.0
    assert unresolved_docling.scores.total == 0.0


def test_reconciled_page_serializes_mapping_records() -> None:
    native_block = TextBlock(
        block_id="P0001-B0001",
        page_number=1,
        block_index=1,
        bbox=bbox(50, 100, 550, 140),
        text="Mapped paragraph.",
    )
    hint = DoclingOrderElement(
        element_id="#/texts/mapped",
        page_number=1,
        order_index=0,
        text="Mapped paragraph.",
        bbox=native_block.bbox,
        role="body",
    )

    page = reconcile_page(
        [native_block],
        600,
        800,
        docling_elements=[hint],
        docling_page_complete=True,
    )

    payload = page.to_dict()
    assert payload["mapping_records"] == [
        {
            "mapping_id": "P0001-MAP0001",
            "page_number": 1,
            "relationship": "one_to_one",
            "status": "matched",
            "native_block_ids": ["P0001-B0001"],
            "docling_element_ids": ["#/texts/mapped"],
            "scores": {
                "text": 1.0,
                "bbox": 1.0,
                "role": 1.0,
                "sequence": 1.0,
                "total": 1.0,
            },
            "reason": "globally_selected_sequence_aware_candidate",
        }
    ]
