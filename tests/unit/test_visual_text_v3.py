from __future__ import annotations

from legiverted.chunk.page_safe import build_page_safe_chunks
from legiverted.models import BoundingBox, PageRecord, SemanticBlockRecord, TextBlock
from legiverted.reconcile.visual_text import apply_canonical_visual_roles


def _semantic(
    semantic_id: str,
    evidence_id: str,
    text: str,
    role: str,
    bbox: BoundingBox,
    order: int,
) -> SemanticBlockRecord:
    return SemanticBlockRecord(
        semantic_block_id=semantic_id,
        page_number=1,
        semantic_order_index=order,
        semantic_order_source="docling",
        semantic_order_confidence=0.95,
        role=role,  # type: ignore[arg-type]
        role_confidence=0.9,
        text=text,
        evidence_block_ids=[evidence_id],
        evidence_bboxes=[bbox],
    )


def test_heatmap_labels_remain_evidence_but_are_excluded_from_semantic_chunks() -> None:
    heatmap_bbox = BoundingBox(x0=90, y0=100, x1=510, y1=390)
    axis_title_bbox = BoundingBox(x0=95, y0=105, x1=210, y1=125)
    caption_bbox = BoundingBox(x0=90, y0=400, x1=510, y1=430)
    body_bbox = BoundingBox(x0=72, y0=470, x1=540, y1=650)
    evidence = [
        TextBlock(
            block_id="P0001-B0001",
            page_number=1,
            block_index=1,
            bbox=heatmap_bbox,
            text="100 99 98 Feature_A Feature_B Category_X",
        ),
        TextBlock(
            block_id="P0001-B0002",
            page_number=1,
            block_index=2,
            bbox=axis_title_bbox,
            text="ASN Categories",
        ),
        TextBlock(
            block_id="P0001-B0003",
            page_number=1,
            block_index=3,
            bbox=caption_bbox,
            text="Figure 6: Synthetic heatmap.",
        ),
        TextBlock(
            block_id="P0001-B0004",
            page_number=1,
            block_index=4,
            bbox=body_bbox,
            text="Body discussion remains available for retrieval.",
        ),
    ]
    page = PageRecord(
        page_index=0,
        page_number=1,
        width=600,
        height=800,
        raw_text="\n".join(block.text for block in evidence),
        normalized_text="\n".join(block.text for block in evidence),
        character_count=sum(len(block.text) for block in evidence),
        blocks=evidence,
    )
    semantic = [
        _semantic("P0001-S0001", "P0001-B0001", evidence[0].text, "body", heatmap_bbox, 0),
        _semantic("P0001-S0002", "P0001-B0002", evidence[1].text, "title", axis_title_bbox, 1),
        _semantic("P0001-S0003", "P0001-B0003", evidence[2].text, "caption", caption_bbox, 2),
        _semantic("P0001-S0004", "P0001-B0004", evidence[3].text, "body", body_bbox, 3),
    ]

    counts = apply_canonical_visual_roles(
        [page],
        semantic,
        [
            {
                "canonical_figure_id": "FIG-P0001-001",
                "page_number": 1,
                "bbox": heatmap_bbox.as_list(),
                "caption_id": "P0001-S0003",
            }
        ],
        [],
        include_figure_text_in_chunks=False,
    )

    assert counts == {"figure_text_blocks": 2, "table_text_blocks": 0}
    assert semantic[0].role == "figure_text"
    assert semantic[0].excluded_from_chunks is True
    assert semantic[0].canonical_figure_ids == ["FIG-P0001-001"]
    assert evidence[0].role == "figure_text"
    assert evidence[0].excluded_from_semantic is True
    assert semantic[1].role == "figure_text"
    assert semantic[1].excluded_from_chunks is True
    assert semantic[2].role == "caption"
    assert semantic[2].excluded_from_chunks is False
    assert "Feature_A" not in page.semantic_text
    assert "ASN Categories" not in page.semantic_text
    assert "Synthetic heatmap" in page.semantic_text
    assert "Body discussion" in page.semantic_text

    chunks = build_page_safe_chunks("DOC-HEATMAP", [page], 1000, semantic)
    assert len(chunks) == 1
    assert "Feature_A" not in chunks[0].text
    assert chunks[0].semantic_block_ids == ["P0001-S0003", "P0001-S0004"]


def test_canonical_table_caption_is_not_reclassified_when_crop_contains_it() -> None:
    table_bbox = BoundingBox(x0=70, y0=100, x1=530, y1=330)
    caption_bbox = BoundingBox(x0=75, y0=105, x1=525, y1=130)
    cells_bbox = BoundingBox(x0=80, y0=145, x1=520, y1=310)
    evidence = [
        TextBlock(
            block_id="P0001-B0001",
            page_number=1,
            block_index=1,
            bbox=caption_bbox,
            text="Table 2. Synthetic measurements.",
        ),
        TextBlock(
            block_id="P0001-B0002",
            page_number=1,
            block_index=2,
            bbox=cells_bbox,
            text="System Score Alpha 0.75",
        ),
    ]
    page = PageRecord(
        page_index=0,
        page_number=1,
        width=600,
        height=800,
        raw_text="\n".join(block.text for block in evidence),
        normalized_text="\n".join(block.text for block in evidence),
        character_count=sum(len(block.text) for block in evidence),
        blocks=evidence,
    )
    semantic = [
        _semantic("P0001-S0001", "P0001-B0001", evidence[0].text, "caption", caption_bbox, 0),
        _semantic("P0001-S0002", "P0001-B0002", evidence[1].text, "body", cells_bbox, 1),
    ]

    counts = apply_canonical_visual_roles(
        [page],
        semantic,
        [],
        [
            {
                "canonical_table_id": "TABLE-P0001-001",
                "page_number": 1,
                "bbox": table_bbox.as_list(),
                "caption": "Table 2. Synthetic measurements.",
                "caption_id": "#/texts/9",
            }
        ],
        include_figure_text_in_chunks=False,
    )

    assert counts == {"figure_text_blocks": 0, "table_text_blocks": 1}
    assert semantic[0].role == "caption"
    assert semantic[0].excluded_from_chunks is False
    assert semantic[1].role == "table_text"
    assert semantic[1].excluded_from_chunks is True
    assert "Synthetic measurements" in page.semantic_text
    assert "Alpha" not in page.semantic_text
