from __future__ import annotations

import json
import re
from pathlib import Path

import pymupdf

from legiverted.extract.vector_visuals import detect_vector_visual_regions


def _write_vector_chart(path: Path) -> None:
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 72), "Synthetic vector chart", fontsize=16)

    # Page furniture that must not become a candidate visual.
    page.draw_line((72, 88), (540, 88), width=0.8)
    page.draw_line((72, 744), (540, 744), width=0.8)

    # A chart made entirely from PDF vector primitives.
    page.draw_line((110, 500), (500, 500), width=1.2)
    page.draw_line((110, 500), (110, 180), width=1.2)
    for y in range(220, 501, 40):
        page.draw_line((110, y), (500, y), width=0.4, color=(0.8, 0.8, 0.8))
    heights = [95, 180, 130, 250, 205, 285]
    for index, height in enumerate(heights):
        x0 = 135 + index * 55
        page.draw_rect(
            pymupdf.Rect(x0, 500 - height, x0 + 30, 500),
            color=(0.1, 0.3, 0.7),
            fill=(0.3, 0.6, 0.9),
        )
    page.draw_polyline(
        [(125, 430), (190, 360), (250, 390), (315, 280), (380, 320), (465, 215)],
        color=(0.8, 0.15, 0.15),
        width=2,
    )
    page.insert_text((155, 485), "Category A", fontsize=8, rotate=90)
    page.insert_text((320, 485), "Category B", fontsize=8, rotate=90)
    document.save(path)
    document.close()


def _write_decorations(path: Path) -> None:
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 120), "Synthetic body text", fontsize=12)
    page.draw_line((54, 72), (558, 72), width=0.6)
    page.draw_line((54, 735), (558, 735), width=0.6)

    # A deliberately detailed but tiny vector logo-like mark.
    page.draw_rect(pymupdf.Rect(40, 660, 68, 688), width=0.8)
    page.draw_circle((54, 674), 10, width=0.8)
    page.draw_line((44, 664), (64, 684), width=0.8)
    page.draw_line((44, 684), (64, 664), width=0.8)
    page.draw_rect(pymupdf.Rect(49, 669, 59, 679), width=0.8)

    # A large text container must not be mistaken for a scholarly visual.
    shape = page.new_shape()
    for x0, y0, x1, y1 in [
        (120, 220, 260, 220),
        (260, 220, 400, 220),
        (400, 220, 500, 220),
        (500, 220, 500, 360),
        (500, 360, 400, 360),
        (400, 360, 260, 360),
        (260, 360, 120, 360),
        (120, 360, 120, 220),
    ]:
        shape.draw_line((x0, y0), (x1, y1))
    shape.finish(width=0.8)
    shape.commit()
    for index in range(12):
        page.insert_text((135, 240 + index * 9), f"Text line {index}", fontsize=7)
    document.save(path)
    document.close()


def _write_edge_furniture(path: Path) -> None:
    document = pymupdf.open()
    first_page = document.new_page(width=612, height=792)
    first_page.draw_rect(pymupdf.Rect(45, 40, 567, 110), width=1.0)
    for index in range(12):
        x0 = 48 + index * 42
        first_page.draw_rect(pymupdf.Rect(x0, 46, x0 + 34, 104), width=0.5)
    first_page.insert_text((80, 82), "Regular Article - Open Access Journal", fontsize=12)

    last_page = document.new_page(width=612, height=792)
    for row in range(12):
        shape = last_page.new_shape()
        y = 600 + row * 12
        for segment in range(40):
            x = 260 + segment * 5
            shape.draw_line((x, y), (x + 4, y + (segment % 2) * 4))
        shape.finish(width=0.6)
        shape.commit()
    document.save(path)
    document.close()


def test_detects_vector_chart_with_rotated_text(tmp_path: Path) -> None:
    pdf_path = tmp_path / "vector-chart.pdf"
    _write_vector_chart(pdf_path)

    with pymupdf.open(pdf_path) as document:
        records = detect_vector_visual_regions(document[0], page_number=1)

    assert len(records) == 1
    record = records[0]
    assert record["source"] == "pymupdf_vector_drawings"
    assert record["primitive_count"] >= 16
    assert record["drawing_count"] >= 10
    assert record["page_area_ratio"] >= 0.20
    assert record["rotated_text_overlap_count"] == 2
    assert record["rotated_text_overlap_ratio"] > 0
    assert record["confidence"] >= 0.80
    assert "ROTATED_TEXT_OVERLAP" in record["risk_flags"]
    assert json.loads(json.dumps(record, sort_keys=True)) == record


def test_discards_rules_and_tiny_logo_like_regions(tmp_path: Path) -> None:
    pdf_path = tmp_path / "decorations.pdf"
    _write_decorations(pdf_path)

    with pymupdf.open(pdf_path) as document:
        records = detect_vector_visual_regions(document[0], page_number=1)

    assert records == []


def test_vector_visual_ids_are_stable_across_reopens(tmp_path: Path) -> None:
    pdf_path = tmp_path / "stable-vector-chart.pdf"
    _write_vector_chart(pdf_path)

    with pymupdf.open(pdf_path) as first_document:
        first = detect_vector_visual_regions(first_document[0], page_number=7)
    with pymupdf.open(pdf_path) as second_document:
        second = detect_vector_visual_regions(second_document[0], page_number=7)

    assert first == second
    assert len(first) == 1
    assert re.fullmatch(r"VEC-P0007-[0-9a-f]{16}", first[0]["vector_visual_id"])


def test_retains_edge_furniture_as_low_confidence_vector_evidence(tmp_path: Path) -> None:
    pdf_path = tmp_path / "edge-furniture.pdf"
    _write_edge_furniture(pdf_path)

    with pymupdf.open(pdf_path) as document:
        banner_records = detect_vector_visual_regions(document[0], page_number=1)
        promotion_records = detect_vector_visual_regions(document[1], page_number=2)

    assert len(banner_records) == 1
    assert "LIKELY_PAGE_FURNITURE" in banner_records[0]["risk_flags"]
    assert banner_records[0]["confidence"] == 0.55
    assert len(promotion_records) == 1
    assert "LIKELY_PAGE_FURNITURE" in promotion_records[0]["risk_flags"]
    assert promotion_records[0]["confidence"] == 0.55
