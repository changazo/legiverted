from legiverted.models import BoundingBox, TextBlock
from legiverted.reconcile.page_numbering import (
    detect_page_number_candidates,
    reconcile_printed_page_labels,
)


def make_block(page: int, index: int, text: str, y0: float, y1: float) -> TextBlock:
    return TextBlock(
        block_id=f"P{page:04d}-B{index:04d}",
        page_number=page,
        block_index=index,
        bbox=BoundingBox(x0=500, y0=y0, x1=540, y1=y1),
        text=text,
    )


def test_detects_and_reconciles_numeric_footer_sequence() -> None:
    candidate_sets = []
    for page, label in enumerate((82232, 82233, 82234), start=1):
        blocks = [make_block(page, 1, str(label), 760, 775)]
        candidate_sets.append(detect_page_number_candidates(blocks, 612, 792))
    labels = reconcile_printed_page_labels(candidate_sets)
    assert [label.value if label else None for label in labels] == ["82232", "82233", "82234"]
    assert all(label and label.confidence > 0.8 for label in labels)
