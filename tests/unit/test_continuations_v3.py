from __future__ import annotations

from legiverted.chunk.page_safe import build_page_safe_chunks
from legiverted.models import BoundingBox, PageRecord, SemanticBlockRecord
from legiverted.reconcile.continuations import build_cross_page_assemblies


def _page(page_number: int) -> PageRecord:
    return PageRecord(
        page_index=page_number - 1,
        page_number=page_number,
        width=600,
        height=800,
        raw_text=f"native page {page_number}",
        normalized_text=f"native page {page_number}",
        character_count=20,
        semantic_order_source="docling",
        semantic_order_confidence=0.95,
    )


def _block(
    page_number: int,
    text: str,
    *,
    order: int = 0,
    role: str = "body",
    y0: float = 60,
    y1: float = 140,
) -> SemanticBlockRecord:
    evidence_id = f"P{page_number:04d}-B{order + 1:04d}"
    return SemanticBlockRecord(
        semantic_block_id=f"P{page_number:04d}-S{order:04d}",
        page_number=page_number,
        semantic_order_index=order,
        semantic_order_source="docling",
        semantic_order_confidence=0.95,
        physical_order_index=order,
        role=role,  # type: ignore[arg-type]
        role_confidence=0.95,
        text=text,
        evidence_block_ids=[evidence_id],
        evidence_bboxes=[BoundingBox(x0=72, y0=y0, x1=528, y1=y1)],
    )


def test_three_page_continuation_sets_bidirectional_flags_and_keeps_chunks_page_safe() -> None:
    pages = [_page(1), _page(2), _page(3)]
    blocks = [
        _block(1, "A cross-page para-", y0=650, y1=760),
        _block(2, "graph continues across", y0=60, y1=140),
        _block(3, "three physical pages.", y0=60, y1=140),
    ]

    assemblies = build_cross_page_assemblies(pages, blocks)

    assert len(assemblies) == 1
    assembly = assemblies[0]
    assert assembly.page_numbers == [1, 2, 3]
    assert assembly.text == "A cross-page paragraph continues across three physical pages."
    assert assembly.transformations == ["dehyphenated_cross_page_boundary"]
    assert [segment.page_number for segment in assembly.segments] == [1, 2, 3]
    assert blocks[0].continues_from_previous_page is False
    assert blocks[0].continues_to_next_page is True
    assert blocks[1].continues_from_previous_page is True
    assert blocks[1].continues_to_next_page is True
    assert blocks[2].continues_from_previous_page is True
    assert blocks[2].continues_to_next_page is False
    assert {block.paragraph_id for block in blocks} == {assembly.paragraph_id}

    chunks = build_page_safe_chunks("DOC-CONT", pages, 1000, blocks)
    assert [chunk.page_number for chunk in chunks] == [1, 2, 3]
    assert all(chunk.paragraph_ids == [assembly.paragraph_id] for chunk in chunks)
    assert all(
        all(block_id.startswith(f"P{chunk.page_number:04d}-") for block_id in chunk.block_ids)
        for chunk in chunks
    )


def test_terminal_punctuation_rejects_cross_page_continuation() -> None:
    pages = [_page(1), _page(2)]
    blocks = [
        _block(1, "This paragraph is complete.", y0=650, y1=760),
        _block(2, "a new paragraph begins here", y0=60, y1=140),
    ]

    assert build_cross_page_assemblies(pages, blocks) == []
    assert all(block.paragraph_id is None for block in blocks)
    assert all(not block.continues_from_previous_page for block in blocks)
    assert all(not block.continues_to_next_page for block in blocks)


def test_heading_before_next_page_body_rejects_continuation() -> None:
    pages = [_page(1), _page(2)]
    left = _block(1, "unfinished thought", y0=650, y1=760)
    heading = _block(2, "2 New Section", order=0, role="heading", y0=50, y1=80)
    right = _block(2, "new section body starts", order=1, y0=90, y1=160)

    assert build_cross_page_assemblies(pages, [left, heading, right]) == []
    assert left.paragraph_id is None
    assert right.paragraph_id is None
