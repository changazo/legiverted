from __future__ import annotations

from legiverted.models import BoundingBox, PageRecord, TextBlock, TextLine, TextSpan
from legiverted.reconcile.semantic import (
    BlockRole,
    DoclingOrderElement,
    classify_block_roles,
    detect_repeated_furniture,
    furniture_contamination,
    reconcile_document,
    reconcile_page,
    semantic_blocks,
)


def block(
    index: int,
    text: str,
    bbox: tuple[float, float, float, float],
    *,
    page_number: int = 1,
    font_size: float | None = None,
    flags: int = 0,
) -> TextBlock:
    box = BoundingBox(x0=bbox[0], y0=bbox[1], x1=bbox[2], y1=bbox[3])
    spans = (
        [TextSpan(text=text, bbox=box, font="Fixture", size=font_size, flags=flags)]
        if font_size is not None
        else []
    )
    lines = [TextLine(bbox=box, text=text, spans=spans)] if spans else []
    return TextBlock(
        block_id=f"P{page_number:04d}-B{index:04d}",
        page_number=page_number,
        block_index=index,
        bbox=box,
        text=text,
        lines=lines,
    )


def page(number: int, blocks: list[TextBlock]) -> PageRecord:
    text = "\n".join(item.text for item in blocks)
    return PageRecord(
        page_index=number - 1,
        page_number=number,
        width=600,
        height=800,
        raw_text=text,
        normalized_text=text,
        character_count=len(text),
        blocks=blocks,
    )


def test_two_asymmetric_columns_are_completed_with_full_width_interruptions() -> None:
    # Native y/x order alternates columns, which is the failure mode this layer
    # must correct.  The right column is deliberately narrower and offset.
    blocks = [
        block(1, "A scholarly title", (40, 20, 560, 55), font_size=22),
        block(2, "Left one", (45, 100, 285, 135), font_size=10),
        block(3, "Right one", (345, 102, 565, 138), font_size=10),
        block(4, "Left two", (45, 145, 285, 180), font_size=10),
        block(5, "Right two", (345, 147, 565, 182), font_size=10),
        block(6, "2. Shared heading", (45, 210, 565, 238), font_size=14),
        block(7, "Left three", (45, 260, 285, 295), font_size=10),
        block(8, "Right three", (345, 262, 565, 298), font_size=10),
        block(9, "Left four", (45, 305, 285, 340), font_size=10),
        block(10, "Right four", (345, 307, 565, 342), font_size=10),
    ]

    result = reconcile_page(blocks, 600, 800)

    assert [item.text for item in result.blocks] == [
        "A scholarly title",
        "Left one",
        "Left two",
        "Right one",
        "Right two",
        "2. Shared heading",
        "Left three",
        "Left four",
        "Right three",
        "Right four",
    ]
    assert [item.semantic_order_index for item in result.blocks] == list(range(10))
    assert sorted(item.physical_order_index for item in result.blocks) == list(range(10))
    assert result.metrics.detected_column_count == 2
    assert result.metrics.physical_column_transitions > result.metrics.semantic_column_transitions
    assert not result.metrics.column_interleaving_risk
    assert result.metrics.semantic_order_reliable
    assert any(region.split_x is not None for region in result.regions)
    assert all(item.evidence_block_ids == (item.block_id,) for item in result.blocks)
    assert all(item.evidence_bboxes == (item.bbox,) for item in result.blocks)
    assert {
        item.semantic_order_source
        for item in result.blocks
        if item.text.startswith(("Left", "Right"))
    } == {"geometric_fallback"}


def test_staggered_columns_are_not_fragmented_by_a_gutter_protrusion() -> None:
    blocks = [
        block(1, "https://doi.org/fixture", (45, 25, 555, 45), font_size=8),
        block(2, "Left upper", (45, 85, 295, 135), font_size=10),
        block(3, "Right upper and taller", (325, 88, 565, 175), font_size=10),
        block(4, "Left second", (45, 140, 295, 190), font_size=10),
        block(5, "Right heading", (325, 205, 405, 225), font_size=12),
        block(6, "Left heading", (45, 230, 245, 250), font_size=12),
        block(7, "Right middle", (325, 235, 565, 335), font_size=10),
        block(8, "Left middle", (45, 260, 300, 350), font_size=10),
        block(9, "Left lower", (45, 360, 295, 475), font_size=10),
        # This is still a left-column paragraph.  Its final line protrudes only
        # slightly past the gutter and must not become a full-width separator.
        block(10, "Left gutter protrusion", (45, 480, 325, 590), font_size=10),
        block(11, "Left final", (45, 600, 295, 700), font_size=10),
        block(12, "Right long continuation", (325, 345, 565, 700), font_size=10),
        block(13, "3", (297, 740, 303, 755), font_size=8),
    ]

    result = reconcile_page(blocks, 600, 780)

    assert [item.block_id for item in result.blocks] == [
        "P0001-B0001",
        "P0001-B0002",
        "P0001-B0004",
        "P0001-B0006",
        "P0001-B0008",
        "P0001-B0009",
        "P0001-B0010",
        "P0001-B0011",
        "P0001-B0003",
        "P0001-B0005",
        "P0001-B0007",
        "P0001-B0012",
        "P0001-B0013",
    ]
    two_column_regions = [region for region in result.regions if region.column_count == 2]
    assert len(two_column_regions) == 1
    assert two_column_regions[0].confidence >= 0.70
    assert not result.metrics.column_interleaving_risk
    assert result.metrics.semantic_order_reliable


def test_single_column_order_is_recorded_as_native_single_column() -> None:
    blocks = [
        block(1, "First paragraph.", (60, 90, 540, 140)),
        block(2, "Second paragraph.", (60, 160, 540, 210)),
    ]

    result = reconcile_page(blocks, 600, 800)

    assert [item.block_id for item in result.blocks] == ["P0001-B0001", "P0001-B0002"]
    assert {item.semantic_order_source for item in result.blocks} == {"native_single_column"}
    assert all(item.semantic_order_confidence == 0.97 for item in result.blocks)
    assert result.metrics.semantic_order_reliable


def test_complete_reliable_docling_order_takes_precedence_and_records_mapping() -> None:
    blocks = [
        block(1, "Native first", (50, 100, 280, 140)),
        block(2, "Native second", (330, 100, 560, 140)),
    ]
    hints = [
        DoclingOrderElement(
            element_id="#/texts/first",
            page_number=1,
            order_index=0,
            text="Native first",
            bbox=BoundingBox(x0=50, y0=100, x1=280, y1=140),
            role="body",
        ),
        DoclingOrderElement(
            element_id="#/texts/second",
            page_number=1,
            order_index=1,
            text="Native second",
            bbox=BoundingBox(x0=330, y0=100, x1=560, y1=140),
            role="body",
        ),
    ]

    result = reconcile_page(
        blocks,
        600,
        800,
        docling_elements=hints,
        docling_page_complete=True,
        docling_page_reliable=True,
    )

    assert [item.text for item in result.blocks] == ["Native first", "Native second"]
    assert {item.semantic_order_source for item in result.blocks} == {"docling"}
    assert result.blocks[0].docling_element_ids == ("#/texts/first",)
    assert result.metrics.docling_mapping_ratio == 1.0
    assert result.metrics.docling_order_accepted
    assert not result.unresolved_evidence_block_ids


def test_docling_order_that_reverses_columns_is_rejected() -> None:
    blocks = [
        block(1, "Left column", (50, 100, 280, 140)),
        block(2, "Right column", (330, 100, 560, 140)),
    ]
    hints = [
        DoclingOrderElement(
            element_id="#/texts/right",
            page_number=1,
            order_index=0,
            text="Right column",
            bbox=blocks[1].bbox,
        ),
        DoclingOrderElement(
            element_id="#/texts/left",
            page_number=1,
            order_index=1,
            text="Left column",
            bbox=blocks[0].bbox,
        ),
    ]

    result = reconcile_page(
        blocks,
        600,
        800,
        docling_elements=hints,
        docling_page_complete=True,
        docling_page_reliable=True,
    )

    assert [item.text for item in result.blocks] == ["Left column", "Right column"]
    assert {item.semantic_order_source for item in result.blocks} == {"geometric_fallback"}
    assert not result.metrics.docling_order_accepted
    assert not result.metrics.docling_candidate_forward_columns
    assert result.metrics.docling_rejection_reason == "candidate_reverses_or_reenters_columns"


def test_docling_order_that_reverses_within_a_column_is_rejected() -> None:
    blocks = [
        block(1, "Left upper", (50, 100, 280, 140)),
        block(2, "Right upper", (330, 100, 560, 140)),
        block(3, "Left lower", (50, 160, 280, 200)),
        block(4, "Right lower", (330, 160, 560, 200)),
    ]
    hints = [
        DoclingOrderElement(
            element_id="#/texts/left-lower",
            page_number=1,
            order_index=0,
            text="Left lower",
            bbox=blocks[2].bbox,
        ),
        DoclingOrderElement(
            element_id="#/texts/left-upper",
            page_number=1,
            order_index=1,
            text="Left upper",
            bbox=blocks[0].bbox,
        ),
        DoclingOrderElement(
            element_id="#/texts/right-upper",
            page_number=1,
            order_index=2,
            text="Right upper",
            bbox=blocks[1].bbox,
        ),
        DoclingOrderElement(
            element_id="#/texts/right-lower",
            page_number=1,
            order_index=3,
            text="Right lower",
            bbox=blocks[3].bbox,
        ),
    ]

    result = reconcile_page(
        blocks,
        600,
        800,
        docling_elements=hints,
        docling_page_complete=True,
        docling_page_reliable=True,
    )

    assert [item.text for item in result.blocks] == [
        "Left upper",
        "Left lower",
        "Right upper",
        "Right lower",
    ]
    assert not result.metrics.docling_order_accepted
    assert result.metrics.docling_rejection_reason == "candidate_reorders_within_column"


def test_centered_first_page_furniture_does_not_hide_two_column_body() -> None:
    blocks = [
        block(1, "A centered scholarly title", (40, 40, 560, 75)),
        block(2, "Researcher One  Researcher Two", (125, 95, 475, 120)),
        block(3, "University One  Research Institute Two", (140, 130, 460, 165)),
        block(4, "Abstract", (155, 205, 210, 230)),
        # This is a continuation in the right column, but a faulty upstream
        # reading order places it before the left-column abstract.
        block(5, "right-column introduction continuation", (310, 215, 530, 310)),
        block(6, "left-column abstract completed", (70, 240, 290, 510)),
        block(7, "right-column introduction remainder", (310, 320, 530, 555)),
        block(8, "1 Introduction", (70, 550, 170, 575)),
        block(9, "left-column introduction begins", (70, 585, 290, 735)),
        block(10, "1", (292, 765, 307, 780)),
        block(11, "Proceedings footer line", (145, 790, 455, 805)),
    ]
    hints = [
        DoclingOrderElement(
            element_id=f"#/texts/{index}",
            page_number=1,
            order_index=index,
            text=item.text,
            bbox=item.bbox,
        )
        for index, item in enumerate(blocks)
    ]

    result = reconcile_page(
        blocks,
        600,
        820,
        docling_elements=hints,
        docling_page_complete=True,
    )

    ordered_ids = [item.block_id for item in result.blocks]
    assert result.metrics.detected_column_count == 2
    assert not result.metrics.docling_order_accepted
    assert result.metrics.docling_rejection_reason == "candidate_reverses_or_reenters_columns"
    assert ordered_ids.index("P0001-B0006") < ordered_ids.index("P0001-B0005")
    assert ordered_ids.index("P0001-B0009") < ordered_ids.index("P0001-B0005")


def test_full_width_caption_reveals_columns_below_dense_visual_labels() -> None:
    blocks = [
        block(1, "visual label one", (155, 80, 205, 100)),
        block(2, "visual label two", (205, 120, 255, 140)),
        block(3, "visual label three", (255, 160, 305, 180)),
        block(4, "visual label four", (305, 200, 355, 220)),
        block(5, "visual label five", (355, 240, 405, 260)),
        block(6, "visual label six", (405, 280, 455, 300)),
        block(
            7,
            "Figure 1. A broad caption separates the visual from the article body.",
            (40, 380, 560, 410),
        ),
        # Upstream order starts with the right column and then alternates.
        block(8, "Right body one", (330, 440, 560, 510)),
        block(9, "Left body one", (40, 440, 285, 510)),
        block(10, "Right body two", (330, 530, 560, 600)),
        block(11, "Left body two", (40, 530, 285, 600)),
    ]
    hints = [
        DoclingOrderElement(
            element_id=f"#/texts/{index}",
            page_number=1,
            order_index=index,
            text=item.text,
            bbox=item.bbox,
        )
        for index, item in enumerate(blocks)
    ]

    result = reconcile_page(
        blocks,
        600,
        800,
        docling_elements=hints,
        docling_page_complete=True,
    )

    ordered_ids = [item.block_id for item in result.blocks]
    assert result.metrics.detected_column_count == 2
    assert not result.metrics.docling_order_accepted
    assert result.metrics.docling_rejection_reason == "candidate_reverses_or_reenters_columns"
    assert ordered_ids.index("P0001-B0009") < ordered_ids.index("P0001-B0008")
    assert ordered_ids.index("P0001-B0011") < ordered_ids.index("P0001-B0008")


def test_multiple_docling_paragraphs_map_to_one_native_evidence_block() -> None:
    native = block(
        1,
        "First semantic paragraph. Second semantic paragraph.",
        (50, 100, 550, 190),
    )
    hints = [
        DoclingOrderElement(
            element_id="#/texts/first",
            page_number=1,
            order_index=0,
            text="First semantic paragraph.",
            bbox=BoundingBox(x0=50, y0=100, x1=550, y1=140),
        ),
        DoclingOrderElement(
            element_id="#/texts/second",
            page_number=1,
            order_index=1,
            text="Second semantic paragraph.",
            bbox=BoundingBox(x0=50, y0=145, x1=550, y1=190),
        ),
    ]

    result = reconcile_page(
        [native],
        600,
        800,
        docling_elements=hints,
        docling_page_complete=True,
    )

    assert result.blocks[0].docling_element_ids == (
        "#/texts/first",
        "#/texts/second",
    )
    assert not result.unresolved_docling_element_ids
    assert result.metrics.docling_mapping_ratio == 1.0


def test_incomplete_docling_page_falls_back_and_records_unresolved_elements() -> None:
    blocks = [
        block(1, "Left one", (45, 100, 280, 140)),
        block(2, "Right one", (330, 100, 565, 140)),
        block(3, "Left two", (45, 150, 280, 190)),
        block(4, "Right two", (330, 150, 565, 190)),
    ]
    hints = [
        DoclingOrderElement(
            element_id="matched",
            page_number=1,
            order_index=0,
            text="Left one",
            bbox=blocks[0].bbox,
        ),
        DoclingOrderElement(
            element_id="unmatched",
            page_number=1,
            order_index=1,
            text="Text that does not occur natively",
            bbox=BoundingBox(x0=50, y0=500, x1=250, y1=540),
        ),
    ]

    result = reconcile_page(
        blocks,
        600,
        800,
        docling_elements=hints,
        docling_page_complete=False,
    )

    assert {item.semantic_order_source for item in result.blocks} == {"geometric_fallback"}
    assert result.unresolved_docling_element_ids == ("unmatched",)
    assert set(result.unresolved_evidence_block_ids) == {
        "P0001-B0002",
        "P0001-B0003",
        "P0001-B0004",
    }
    # Coverage remains explicitly incomplete, but the monotonic geometric
    # fallback resolves the body columns and should not be mislabeled as an
    # interleaving defect.
    assert result.metrics.docling_rejection_reason == "page_coverage_incomplete"
    assert not result.metrics.column_interleaving_risk
    assert result.metrics.semantic_order_reliable


def test_repeated_furniture_is_retained_but_excluded_from_semantic_content() -> None:
    pages = []
    for page_number in range(1, 4):
        blocks = [
            block(
                1,
                "EXAMPLE ET AL. RUNNING TITLE",
                (55, 15, 400, 34),
                page_number=page_number,
                font_size=8,
            ),
            block(
                2,
                f"Unique body text on page {page_number}.",
                (55, 100, 545, 180),
                page_number=page_number,
                font_size=11,
            ),
            block(
                3,
                f"Proceedings footer | {page_number}",
                (55, 770, 545, 790),
                page_number=page_number,
                font_size=8,
            ),
        ]
        pages.append(page(page_number, blocks))

    repeated = detect_repeated_furniture(pages)
    result = reconcile_document(pages)

    assert repeated["P0001-B0001"] == "header"
    assert repeated["P0001-B0003"] == "footer"
    first = result.pages[0]
    assert {item.block_id for item in first.blocks} == {
        "P0001-B0001",
        "P0001-B0002",
        "P0001-B0003",
    }
    assert [item.text for item in semantic_blocks(first)] == ["Unique body text on page 1."]
    assert first.omitted_evidence_block_ids == ("P0001-B0001", "P0001-B0003")
    assert furniture_contamination(first, ["P0001-B0001", "P0001-B0002"]) == ("P0001-B0001",)
    payload = first.blocks[0].to_dict()
    assert payload["physical_order_index"] == 0
    assert isinstance(payload["semantic_order_index"], int)
    assert payload["semantic_order_source"] in {
        "docling",
        "geometric_fallback",
        "native_single_column",
    }
    assert isinstance(payload["semantic_order_confidence"], float)


def test_roles_cover_caption_footnote_stamp_and_title() -> None:
    blocks = [
        block(1, "Main Study Title", (50, 30, 550, 70), font_size=22),
        block(2, "Figure 1. An explanatory diagram", (50, 500, 280, 530), font_size=9),
        block(3, "1 A scholarly footnote", (50, 650, 280, 680), font_size=7),
        block(4, "arXiv:1234.5678", (2, 200, 25, 500), font_size=8),
        block(5, "Ordinary body paragraph.", (50, 150, 550, 210), font_size=11),
    ]

    roles = classify_block_roles(blocks, 600, 800)

    assert roles["P0001-B0001"] == "title"
    assert roles["P0001-B0002"] == "caption"
    assert roles["P0001-B0003"] == "footnote"
    assert roles["P0001-B0004"] == "stamp"
    assert roles["P0001-B0005"] == "body"


def test_proceedings_footer_is_evidence_but_not_retrieval_content() -> None:
    blocks = [
        block(1, "Body paragraph.", (55, 520, 290, 610), font_size=10),
        block(
            2,
            "Proceedings of the 42nd International Conference on Machine Learning. "
            "PMLR 267, 2025. Copyright 2025 by the author(s).",
            (55, 643, 290, 677),
            font_size=8,
        ),
    ]

    result = reconcile_page(blocks, 600, 792)

    footer = next(item for item in result.blocks if item.block_id == "P0001-B0002")
    assert footer.role == "footer"
    assert not footer.included_in_semantic_chunks
    assert footer.block_id in result.omitted_evidence_block_ids


def test_journal_header_and_tacl_furniture_are_excluded() -> None:
    blocks = [
        block(1, "REVIEW", (40, 20, 190, 70), font_size=24),
        block(2, "https://doi.org/10.1038/example", (400, 45, 560, 60), font_size=7),
        block(3, "Synthetic Survey Article", (50, 100, 400, 145), font_size=20),
        block(6, "Ordinary scholarly body.", (50, 180, 550, 260), font_size=10),
        block(
            4,
            "Transactions of the Association for Computational Linguistics, vol. 12.",
            (50, 735, 550, 750),
            font_size=7,
        ),
        block(
            5,
            "Action Editor: Editor Name. Submission batch: 8/2023.",
            (50, 752, 550, 768),
            font_size=7,
        ),
    ]

    result = reconcile_page(blocks, 600, 800)
    by_id = {item.block_id: item for item in result.blocks}

    assert by_id["P0001-B0001"].role == "header"
    assert by_id["P0001-B0002"].role == "header"
    assert by_id["P0001-B0003"].role == "title"
    assert by_id["P0001-B0004"].role == "footer"
    assert by_id["P0001-B0005"].role == "footer"
    assert [item.text for item in semantic_blocks(result)] == [
        "Synthetic Survey Article",
        "Ordinary scholarly body.",
    ]


def test_generic_docling_text_does_not_erase_affiliation_role() -> None:
    affiliation = block(
        1,
        "Microsoft Research; University of Michigan. Correspondence to: author@example.org",
        (55, 610, 290, 650),
        font_size=8,
    )
    hint = DoclingOrderElement(
        element_id="#/texts/affiliation",
        page_number=1,
        order_index=0,
        text=affiliation.text,
        bbox=affiliation.bbox,
        role="body",
    )

    result = reconcile_page(
        [affiliation],
        600,
        792,
        docling_elements=[hint],
        docling_page_complete=True,
    )

    assert result.blocks[0].role == "affiliation"


def test_lowercase_prose_followed_by_year_is_not_an_affiliation() -> None:
    prose = block(
        1,
        "The window ranged between 512 and 2048 tokens in the experiment.",
        (330, 240, 560, 320),
        font_size=10,
    )

    roles = classify_block_roles([prose], 600, 800)

    assert roles[prose.block_id] == "body"


def test_algorithmic_label_is_not_misclassified_as_algorithm_caption() -> None:
    label = block(
        1,
        "Algorithmic justice",
        (220, 120, 285, 135),
        font_size=7,
    )

    roles = classify_block_roles([label], 600, 800)

    assert roles[label.block_id] != "caption"


def test_laboratory_in_later_page_prose_is_not_an_affiliation() -> None:
    prose = block(
        1,
        "Researchers observed human-machine interactions in formal laboratory environments.",
        (330, 240, 560, 340),
        page_number=7,
        font_size=10,
    )

    roles = classify_block_roles([prose], 600, 800)

    assert roles[prose.block_id] == "body"


def test_long_page_one_author_list_and_bold_summary_are_classified() -> None:
    author_text = ", ".join(f"Researcher Name {index}" for index in range(1, 18))
    summary_text = (
        "Machines increasingly mediate social and economic interactions. "
        "This full-width bold summary states the research problem, approach, "
        "and principal contribution before the two-column article body begins."
    )
    blocks = [
        block(1, author_text, (45, 135, 555, 180), font_size=9),
        block(2, summary_text, (50, 210, 550, 285), font_size=10, flags=16),
    ]

    roles = classify_block_roles(blocks, 600, 800)

    assert len(author_text) > 240
    assert roles["P0001-B0001"] == "author"
    assert roles["P0001-B0002"] == "abstract"


def test_long_bottom_column_continuation_is_not_a_footnote() -> None:
    blocks = [
        block(1, "Earlier body text.", (50, 500, 280, 620), font_size=9),
        block(
            2,
            "Human-machine co-behaviour. " + "Continued scholarly body text " * 20,
            (50, 650, 280, 770),
            font_size=8.8,
        ),
        block(3, "5We use the released model version.", (330, 690, 560, 760), font_size=8.8),
    ]

    roles = classify_block_roles(blocks, 600, 800)

    assert roles["P0001-B0002"] == "body"
    assert roles["P0001-B0003"] == "footnote"


def test_page_one_context_refines_roles_and_defers_bottom_notes() -> None:
    blocks = [
        block(1, "A Complete Scholarly Title", (50, 30, 550, 65), font_size=22),
        block(2, "Ada Lovelace 1 Grace Hopper 2", (120, 85, 480, 110), font_size=12),
        block(3, "1 University One 2 Research Institute", (90, 120, 510, 145), font_size=9),
        block(4, "Abstract", (50, 180, 280, 205), font_size=14),
        block(5, "The abstract is completed in this block.", (50, 215, 280, 285), font_size=10),
        block(6, "1. Evaluating Synthetic Systems", (50, 330, 280, 355), font_size=14),
        block(
            7, "The introduction begins in the left column and", (50, 370, 280, 470), font_size=10
        ),
        block(8, "continues directly in the right column.", (330, 370, 560, 470), font_size=10),
        block(9, "1 A bottom scholarly note.", (50, 650, 280, 680), font_size=7),
        block(10, "PROCEEDINGS FOOTER", (50, 775, 550, 795), font_size=7),
    ]
    hint_roles: list[BlockRole] = [
        "heading",
        "table_text",
        "body",
        "heading",
        "author",
        "heading",
        "body",
        "affiliation",
        "footnote",
        "footer",
    ]
    # Docling puts the bottom note/footer before the right-column continuation
    # and provides deliberately noisy role labels for several matched blocks.
    hint_order = [0, 1, 2, 3, 4, 5, 6, 9, 7, 8]
    hints = [
        DoclingOrderElement(
            element_id=f"#/texts/{index}",
            page_number=1,
            order_index=hint_order[index],
            text=item.text,
            bbox=item.bbox,
            role=hint_roles[index],
        )
        for index, item in enumerate(blocks)
    ]

    result = reconcile_page(
        blocks,
        600,
        800,
        page_number=1,
        docling_elements=hints,
        docling_page_complete=True,
    )

    assert [item.block_id for item in result.blocks] == [
        "P0001-B0001",
        "P0001-B0002",
        "P0001-B0003",
        "P0001-B0004",
        "P0001-B0005",
        "P0001-B0006",
        "P0001-B0007",
        "P0001-B0008",
        "P0001-B0009",
        "P0001-B0010",
    ]
    roles = {item.block_id: item.role for item in result.blocks}
    assert roles["P0001-B0001"] == "title"
    assert roles["P0001-B0002"] == "author"
    assert roles["P0001-B0003"] == "affiliation"
    assert roles["P0001-B0004"] == "abstract"
    assert roles["P0001-B0005"] == "abstract"
    assert roles["P0001-B0006"] == "heading"
    assert roles["P0001-B0008"] == "body"
    assert roles["P0001-B0009"] == "footnote"
    assert roles["P0001-B0010"] == "footer"
