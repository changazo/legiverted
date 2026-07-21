from __future__ import annotations

from pathlib import Path
from typing import Any

import pymupdf
import pytest
from PIL import Image, ImageDraw

from legiverted.models import (
    BoundingBox,
    EmbeddedImageRecord,
    OCRConfig,
    PageRecord,
    TextBlock,
)
from legiverted.ocr_regions import (
    _ocr_cache_key,
    _parse_tesseract_tsv_detailed,
    _preprocess_image,
    detect_and_ocr_raster_regions,
)


def test_detailed_tesseract_tsv_preserves_word_boxes() -> None:
    tsv = (
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        "5\t1\t1\t1\t1\t1\t10\t20\t30\t12\t91.5\tAlpha\n"
        "5\t1\t1\t1\t1\t2\t45\t20\t40\t12\t88.0\tBeta\n"
        "4\t1\t1\t1\t1\t0\t0\t0\t100\t20\t-1\tignored\n"
    )

    words, confidences, boxes = _parse_tesseract_tsv_detailed(tsv)

    assert words == ["Alpha", "Beta"]
    assert confidences == [91.5, 88.0]
    assert boxes == [
        {
            "text": "Alpha",
            "confidence": 91.5,
            "left": 10,
            "top": 20,
            "width": 30,
            "height": 12,
        },
        {
            "text": "Beta",
            "confidence": 88.0,
            "left": 45,
            "top": 20,
            "width": 40,
            "height": 12,
        },
    ]


def test_preprocess_is_deterministic_grayscale_scaled_and_cache_sensitive(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    image = Image.new("RGB", (20, 10), "white")
    ImageDraw.Draw(image).rectangle((2, 2, 8, 8), fill="black")
    image.save(source)
    config = OCRConfig(preprocess=True, preprocess_scale=2.0)

    processed, parameters = _preprocess_image(source, config)

    assert processed != source
    assert parameters["enabled"] is True
    assert parameters["output_pixels"] == [40, 20]
    with Image.open(processed) as result:
        assert result.mode == "L"
        assert result.size == (40, 20)
    first_key = _ocr_cache_key("a" * 64, config, "tesseract-test", parameters)
    assert first_key == _ocr_cache_key("a" * 64, config, "tesseract-test", parameters)
    assert first_key != _ocr_cache_key("b" * 64, config, "tesseract-test", parameters)
    assert first_key != _ocr_cache_key("a" * 64, config, "tesseract-new", parameters)


def _mixed_raster_pdf(path: Path) -> None:
    image_document = pymupdf.open()
    image_page = image_document.new_page(width=600, height=360)
    image_page.insert_text((35, 80), "SYNTHETIC RASTER INSTRUCTIONS", fontsize=26)
    image_page.insert_text((35, 145), "Select one deterministic option.", fontsize=18)
    image_bytes = image_page.get_pixmap(alpha=False).tobytes("png")
    image_document.close()

    document = pymupdf.open()
    page = document.new_page(width=600, height=800)
    page.insert_image(pymupdf.Rect(50, 100, 550, 500), stream=image_bytes)
    page.insert_text((55, 535), "Figure 1: Synthetic screenshot", fontsize=10)
    document.save(path)
    document.close()


def _page_and_image() -> tuple[PageRecord, EmbeddedImageRecord]:
    caption = "Figure 1: Synthetic screenshot"
    page = PageRecord(
        page_index=0,
        page_number=1,
        width=600,
        height=800,
        raw_text=caption,
        normalized_text=caption,
        character_count=len(caption),
        blocks=[
            TextBlock(
                block_id="P0001-B0001",
                page_number=1,
                block_index=1,
                bbox=BoundingBox(x0=55, y0=520, x1=400, y1=550),
                text=caption,
            )
        ],
    )
    image = EmbeddedImageRecord(
        image_id="IMG-SYNTHETIC",
        sha256="0" * 64,
        extension="png",
        width=600,
        height=360,
        page_numbers=[1],
        bboxes_by_page={"1": [[50, 100, 550, 500]]},
        path="figures/synthetic.png",
    )
    return page, image


def test_region_ocr_cache_reuses_text_and_maps_word_boxes_to_pdf(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "mixed.pdf"
    _mixed_raster_pdf(source)
    page, image = _page_and_image()
    calls: list[Path] = []

    def fake_ocr(image_path: Path, _config: OCRConfig) -> tuple[str, float, str, dict[str, Any]]:
        calls.append(image_path)
        with Image.open(image_path) as processed:
            pixel_width, pixel_height = processed.size
        return (
            "SYNTHETIC RASTER INSTRUCTIONS",
            93.0,
            "tesseract-test",
            {
                "psm": 6,
                "word_boxes": [
                    {
                        "text": "SYNTHETIC",
                        "confidence": 94.0,
                        "left": pixel_width * 0.1,
                        "top": pixel_height * 0.1,
                        "width": pixel_width * 0.2,
                        "height": pixel_height * 0.1,
                    }
                ],
            },
        )

    monkeypatch.setattr("legiverted.ocr_regions.shutil.which", lambda _name: "tesseract")
    monkeypatch.setattr("legiverted.ocr_regions._tesseract_version", lambda _path: "5.test")
    monkeypatch.setattr("legiverted.ocr_regions._run_region_ocr", fake_ocr)
    config = OCRConfig(
        raster_min_area_ratio=0.1,
        preprocess=True,
        preprocess_scale=2.0,
        cache_enabled=True,
        keep_word_boxes=True,
    )
    cache_dir = tmp_path / "ocr-cache"

    first = detect_and_ocr_raster_regions(
        source,
        [page],
        [image],
        tmp_path / "regions-first",
        tmp_path,
        config,
        cache_dir=cache_dir,
    )
    second = detect_and_ocr_raster_regions(
        source,
        [page],
        [image],
        tmp_path / "regions-second",
        tmp_path,
        config,
        cache_dir=cache_dir,
    )

    assert len(calls) == 1
    assert len(first) == len(second) == 1
    assert first[0].cache_hit is False
    assert second[0].cache_hit is True
    assert first[0].cache_key == second[0].cache_key
    assert first[0].source_image_sha256 == second[0].source_image_sha256
    assert first[0].preprocessing["output_pixels"] == [3000, 2400]
    assert len(first[0].words) == len(second[0].words) == 1
    word = first[0].words[0]
    assert word.text == "SYNTHETIC"
    assert word.confidence == 94.0
    assert word.bbox.as_list() == pytest.approx([100, 140, 200, 180])
    assert len(list(cache_dir.glob("*.json"))) == 1
    assert not list((tmp_path / "regions-first").glob("*-preprocessed.png"))
