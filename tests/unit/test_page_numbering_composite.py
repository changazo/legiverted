from legiverted.models import BoundingBox, TextBlock
from legiverted.reconcile.page_numbering import (
    detect_page_number_candidates,
    reconcile_printed_page_labels,
)


def _footer(page: int, printed_page: int) -> TextBlock:
    return TextBlock(
        block_id=f"P{page:04d}-B0012",
        page_number=page,
        block_index=12,
        bbox=BoundingBox(x0=40, y0=760, x1=570, y1=775),
        text=f"25 APRIL 2019 | VOL 568 | NATURE | {printed_page}",
    )


def test_extracts_printed_page_token_from_composite_footer() -> None:
    candidate_sets = [
        detect_page_number_candidates([_footer(page, printed)], 612, 792)
        for page, printed in enumerate((476, 477, 478), start=1)
    ]

    assert {candidate.value for candidate in candidate_sets[1]} >= {"25", "2019", "568", "477"}
    labels = reconcile_printed_page_labels(candidate_sets)
    assert [label.value if label else None for label in labels] == ["476", "477", "478"]
    assert labels[1] is not None
    assert labels[1].bbox is not None
    assert labels[1].bbox.x0 > 500
    assert labels[1].bbox.x1 <= 570


def test_reassembles_character_spaced_printed_page_tokens() -> None:
    printed_pages = (477, 478, 479)
    candidate_sets = []
    for page, printed in enumerate(printed_pages, start=1):
        printed_text = " ".join(str(printed))
        if page % 2:
            text = f"2 5 A P R I L 2 0 1 9 | V O L 5 6 8 | N A T U R E | {printed_text}"
        else:
            text = f"{printed_text} | N A T U R E | V O L 5 6 8 | 2 5 A P R I L 2 0 1 9"
        block = TextBlock(
            block_id=f"P{page:04d}-B0012",
            page_number=page,
            block_index=12,
            bbox=BoundingBox(x0=40, y0=760, x1=570, y1=775),
            text=text,
        )
        candidate_sets.append(detect_page_number_candidates([block], 612, 792))

    labels = reconcile_printed_page_labels(candidate_sets)
    assert [label.value if label else None for label in labels] == ["477", "478", "479"]
