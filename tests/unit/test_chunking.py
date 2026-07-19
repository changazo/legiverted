from legiverted.chunk.page_safe import build_page_safe_chunks
from legiverted.models import BoundingBox, PageRecord, TextBlock


def page(number: int, text: str) -> PageRecord:
    block = TextBlock(
        block_id=f"P{number:04d}-B0001",
        page_number=number,
        block_index=1,
        bbox=BoundingBox(x0=10, y0=10, x1=100, y1=100),
        text=text,
    )
    return PageRecord(
        page_index=number - 1,
        page_number=number,
        width=612,
        height=792,
        raw_text=text,
        normalized_text=text,
        character_count=len(text),
        blocks=[block],
    )


def test_chunks_never_cross_pages() -> None:
    pages = [page(1, "First page. " * 100), page(2, "Second page. " * 100)]
    chunks = build_page_safe_chunks("doc", pages, max_chars=200)
    assert {chunk.page_number for chunk in chunks} == {1, 2}
    for chunk in chunks:
        assert all(block.startswith(f"P{chunk.page_number:04d}-") for block in chunk.block_ids)
        assert chunk.character_count <= 200
