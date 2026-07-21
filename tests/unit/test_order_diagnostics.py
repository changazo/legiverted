from __future__ import annotations

from legiverted.models import (
    BoundingBox,
    PageRecord,
    SemanticBlockRecord,
    SemanticMappingRecord,
)
from legiverted.reconcile.diagnostics import build_order_diagnostics


def _page() -> PageRecord:
    return PageRecord(
        page_index=0,
        page_number=1,
        width=600,
        height=800,
        raw_text="fixture",
        normalized_text="fixture",
        character_count=7,
        semantic_order_confidence=0.95,
    )


def _semantic(
    index: int,
    evidence_id: str,
    x0: float,
    x1: float,
    *,
    role: str = "body",
) -> SemanticBlockRecord:
    box = BoundingBox(x0=x0, y0=100 + index * 40, x1=x1, y1=130 + index * 40)
    return SemanticBlockRecord(
        semantic_block_id=f"P0001-S{index + 1:04d}",
        page_number=1,
        semantic_order_index=index,
        semantic_order_source="geometric_fallback",
        semantic_order_confidence=0.95,
        role=role,  # type: ignore[arg-type]
        text=f"Block {index}",
        evidence_block_ids=[evidence_id],
        evidence_bboxes=[box],
    )


def _mapping(
    mapping_id: str,
    relation: str,
    *,
    evidence_ids: list[str] | None = None,
    docling_ids: list[str] | None = None,
) -> SemanticMappingRecord:
    return SemanticMappingRecord(
        mapping_id=mapping_id,
        page_number=1,
        relation=relation,  # type: ignore[arg-type]
        status="unresolved",
        evidence_block_ids=evidence_ids or [],
        docling_element_ids=docling_ids or [],
        reason="no_plausible_candidate",
    )


def _report(
    *, reliable: bool, risk: bool, low_confidence_block_count: int = 0
) -> dict[str, object]:
    return {
        "pages": [
            {
                "page_number": 1,
                "regions": [
                    {
                        "region_id": "P0001-R001",
                        "column_count": 2,
                        "split_x": 300,
                        "block_ids": ["B1", "B2", "B3"],
                    }
                ],
                "metrics": {
                    "detected_column_count": 2,
                    "column_interleaving_risk": risk,
                    "semantic_order_reliable": reliable,
                    "low_confidence_block_count": low_confidence_block_count,
                },
            }
        ]
    }


def test_reliable_monotonic_fallback_ignores_docling_enrichment_gaps() -> None:
    blocks = [
        _semantic(0, "B1", 40, 280),
        _semantic(1, "B2", 40, 280),
        _semantic(2, "B3", 330, 570),
    ]
    mappings = [
        _mapping("M1", "unresolved_native", evidence_ids=["B2"]),
        _mapping("M2", "unresolved_docling", docling_ids=["D-extra"]),
    ]

    diagnostics = build_order_diagnostics(
        [_page()],
        blocks,
        mappings,
        _report(reliable=True, risk=False),
        minimum_page_confidence=0.65,
    )

    assert diagnostics == []


def test_ambiguous_native_retrieval_mapping_is_diagnostic() -> None:
    blocks = [
        _semantic(0, "B1", 40, 280),
        _semantic(1, "B2", 330, 570),
    ]
    mappings = [
        _mapping("M-native", "unresolved_native", evidence_ids=["B1"]),
        _mapping("M-docling", "unresolved_docling", docling_ids=["D-extra"]),
    ]

    diagnostics = build_order_diagnostics(
        [_page()],
        blocks,
        mappings,
        _report(reliable=False, risk=True),
        minimum_page_confidence=0.65,
    )

    unresolved = [item for item in diagnostics if item.code == "UNRESOLVED_SEMANTIC_MAPPING"]
    assert len(unresolved) == 1
    assert unresolved[0].related_mapping_ids == ["M-native"]


def test_auxiliary_footnote_does_not_create_body_column_reentry() -> None:
    blocks = [
        _semantic(0, "B1", 40, 280),
        _semantic(1, "B2", 330, 570),
        _semantic(2, "B3", 40, 280, role="footnote"),
    ]

    diagnostics = build_order_diagnostics(
        [_page()],
        blocks,
        [],
        _report(reliable=True, risk=False),
        minimum_page_confidence=0.65,
    )

    assert not any(item.code == "SUSPICIOUS_COLUMN_TRANSITION" for item in diagnostics)


def test_body_column_reentry_remains_diagnostic() -> None:
    blocks = [
        _semantic(0, "B1", 40, 280),
        _semantic(1, "B2", 330, 570),
        _semantic(2, "B3", 40, 280),
    ]

    diagnostics = build_order_diagnostics(
        [_page()],
        blocks,
        [],
        _report(reliable=False, risk=True),
        minimum_page_confidence=0.65,
    )

    suspicious = [item for item in diagnostics if item.code == "SUSPICIOUS_COLUMN_TRANSITION"]
    assert len(suspicious) == 1
    assert suspicious[0].observed_transition == "right_to_left"


def test_low_retrieval_block_confidence_is_not_hidden_by_page_average() -> None:
    diagnostics = build_order_diagnostics(
        [_page()],
        [_semantic(0, "B1", 40, 280)],
        [],
        _report(reliable=False, risk=True, low_confidence_block_count=1),
        minimum_page_confidence=0.65,
    )

    low = [item for item in diagnostics if item.code == "LOW_PAGE_ORDER_CONFIDENCE"]
    assert len(low) == 1
    assert "1 retrieval block(s) remain below" in low[0].reason
