from __future__ import annotations

from legiverted.extract.pymupdf_extractor import _infer_caption
from legiverted.models import BoundingBox, TextBlock


def _block(index: int, text: str, bbox: tuple[float, float, float, float]) -> TextBlock:
    return TextBlock(
        block_id=f"P0001-B{index:04d}",
        page_number=1,
        block_index=index,
        bbox=BoundingBox(x0=bbox[0], y0=bbox[1], x1=bbox[2], y1=bbox[3]),
        text=text,
    )


def _infer(blocks: list[TextBlock], image_bbox: list[float]) -> str | None:
    return _infer_caption(
        blocks,
        [image_bbox],
        page_width=612,
        page_height=792,
    )


def test_nearby_aligned_figure_caption_is_inferred() -> None:
    caption = "Figure 2. Synthetic measurements."

    inferred = _infer(
        [_block(1, caption, (100, 310, 500, 335))],
        [100, 100, 500, 300],
    )

    assert inferred == caption


def test_small_title_icon_does_not_inherit_distant_caption() -> None:
    inferred = _infer(
        [_block(1, "Figure 1. Distant scholarly figure.", (60, 500, 540, 530))],
        [72, 70, 98, 94],
    )

    assert inferred is None


def test_equally_close_caption_below_is_preferred_over_caption_above() -> None:
    above = "Figure 3. Caption above."
    below = "Figure 4. Caption below."

    inferred = _infer(
        [
            _block(1, above, (100, 165, 500, 190)),
            _block(2, below, (100, 410, 500, 435)),
        ],
        [100, 200, 500, 400],
    )

    assert inferred == below


def test_caption_distance_and_horizontal_overlap_are_bounded() -> None:
    too_far = _block(1, "Figure 5. Too far below.", (100, 520, 500, 545))
    horizontally_disjoint = _block(2, "Figure 6. Wrong column.", (520, 405, 600, 430))

    assert _infer([too_far], [100, 200, 500, 400]) is None
    assert _infer([horizontally_disjoint], [100, 200, 500, 400]) is None
