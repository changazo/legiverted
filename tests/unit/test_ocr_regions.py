from __future__ import annotations

from pathlib import Path

import pymupdf

from legiverted.models import (
    BoundingBox,
    EmbeddedImageRecord,
    OCRConfig,
    PageRecord,
    TextBlock,
)
from legiverted.ocr_regions import _parse_tesseract_tsv, detect_and_ocr_raster_regions


def _mixed_page_pdf(path: Path) -> None:
    image_document = pymupdf.open()
    image_page = image_document.new_page(width=600, height=360)
    image_page.insert_text((35, 80), "EXPERIMENTAL INSTRUCTIONS", fontsize=28)
    image_page.insert_text((35, 150), "Select one option and explain your choice.", fontsize=18)
    image_bytes = image_page.get_pixmap(alpha=False).tobytes("png")
    image_document.close()

    document = pymupdf.open()
    page = document.new_page(width=600, height=800)
    page.insert_image(pymupdf.Rect(50, 100, 550, 500), stream=image_bytes)
    page.insert_text((55, 535), "Figure 1: Experimental instruction screenshot", fontsize=10)
    document.save(path)
    document.close()


def test_native_caption_plus_raster_body_triggers_region_risk(
    tmp_path: Path, monkeypatch
) -> None:
    pdf = tmp_path / "mixed.pdf"
    _mixed_page_pdf(pdf)
    page = PageRecord(
        page_index=0,
        page_number=1,
        width=600,
        height=800,
        raw_text="Figure 1: Experimental instruction screenshot",
        normalized_text="Figure 1: Experimental instruction screenshot",
        character_count=46,
        blocks=[
            TextBlock(
                block_id="P0001-B0001",
                page_number=1,
                block_index=1,
                physical_order_index=0,
                bbox=BoundingBox(x0=55, y0=520, x1=400, y1=550),
                text="Figure 1: Experimental instruction screenshot",
            )
        ],
    )
    image = EmbeddedImageRecord(
        image_id="IMG-test",
        sha256="0" * 64,
        extension="png",
        width=600,
        height=360,
        page_numbers=[1],
        bboxes_by_page={"1": [[50, 100, 550, 500]]},
        path="figures/test.png",
    )
    monkeypatch.setattr(
        "legiverted.ocr_regions._run_region_ocr",
        lambda _path, _config: (
            "EXPERIMENTAL INSTRUCTIONS Select one option",
            92.0,
            "tesseract-test",
            {"psm": 6},
        ),
    )
    records = detect_and_ocr_raster_regions(
        pdf,
        [page],
        [image],
        tmp_path / "regions",
        tmp_path,
        OCRConfig(raster_min_area_ratio=0.1),
    )
    assert len(records) == 1
    assert records[0].page_number == 1
    assert records[0].ocr_succeeded
    assert "EXPERIMENTAL INSTRUCTIONS" in records[0].text
    assert records[0].overlapping_native_chars == 0


def test_wide_shallow_raster_prompt_is_not_missed(
    tmp_path: Path, monkeypatch
) -> None:
    pdf = tmp_path / "wide-prompt.pdf"
    _mixed_page_pdf(pdf)
    page = PageRecord(
        page_index=0,
        page_number=1,
        width=600,
        height=800,
        raw_text="Figure 2: User prompt screenshot",
        normalized_text="Figure 2: User prompt screenshot",
        character_count=32,
        blocks=[
            TextBlock(
                block_id="P0001-B0001",
                page_number=1,
                block_index=1,
                physical_order_index=0,
                bbox=BoundingBox(x0=55, y0=190, x1=350, y1=215),
                text="Figure 2: User prompt screenshot",
            )
        ],
    )
    image = EmbeddedImageRecord(
        image_id="IMG-wide-prompt",
        sha256="1" * 64,
        extension="png",
        width=1550,
        height=249,
        page_numbers=[1],
        bboxes_by_page={"1": [[50, 100, 550, 175]]},
        path="figures/wide-prompt.png",
    )
    monkeypatch.setattr(
        "legiverted.ocr_regions._run_region_ocr",
        lambda _path, _config: (
            "Persona description choose one category and return JSON",
            94.0,
            "tesseract-test",
            {"psm": 6},
        ),
    )

    records = detect_and_ocr_raster_regions(
        pdf,
        [page],
        [image],
        tmp_path / "regions",
        tmp_path,
        OCRConfig(),
    )

    assert len(records) == 1
    assert records[0].ocr_succeeded
    detection = records[0].parameters["detection"]
    assert isinstance(detection, dict)
    assert detection["aspect_ratio"] > 5.0
    assert "Persona description" in records[0].text


def test_tesseract_tsv_quotes_do_not_absorb_coordinate_rows() -> None:
    tsv = (
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        "5\t1\t1\t1\t1\t1\t10\t10\t20\t10\t91.0\t\"Care\n"
        "5\t1\t1\t1\t1\t2\t35\t10\t10\t10\t92.0\t&\n"
        "5\t1\t1\t1\t1\t3\t50\t10\t30\t10\t93.0\tService\"\n"
    )

    words, confidences = _parse_tesseract_tsv(tsv)

    assert words == ['"Care', "&", 'Service"']
    assert confidences == [91.0, 92.0, 93.0]
