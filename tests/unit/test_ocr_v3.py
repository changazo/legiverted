from __future__ import annotations

import subprocess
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
    _detect_vertical_panel_segments,
    _native_duplicate_metrics,
    _ocr_cache_key,
    _ocr_confidence_statistics,
    _OCRAttempt,
    _parse_tesseract_tsv_detailed,
    _preprocess_image,
    _run_region_ocr,
    _select_ocr_attempt,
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


def test_ocr_confidence_penalizes_regions_with_uncertain_word_coverage() -> None:
    statistics = _ocr_confidence_statistics(
        [
            {"text": "Alpha", "confidence": 95.0},
            {"text": "x", "confidence": 20.0},
        ],
        minimum_confidence=60.0,
    )

    assert statistics["word_count"] == 2
    assert statistics["raw_mean_confidence"] == pytest.approx(57.5)
    assert statistics["character_weighted_confidence"] == pytest.approx(82.5)
    assert statistics["high_confidence_word_ratio"] == pytest.approx(0.5)
    assert statistics["quality_confidence"] == pytest.approx(68.0625)


def test_native_duplicate_suppression_never_discards_an_added_token() -> None:
    duplicate, exact_metrics = _native_duplicate_metrics(
        "Select the blue option", "Select the blue option"
    )
    additional, additional_metrics = _native_duplicate_metrics(
        "Do not select the blue option", "Do select the blue option"
    )

    assert duplicate is True
    assert exact_metrics["unmatched_ocr_tokens"] == 0
    assert additional is False
    assert additional_metrics["unmatched_ocr_tokens"] == 1


def _attempt(psm: int, text: str, confidence: float) -> _OCRAttempt:
    words = text.split()
    boxes: list[dict[str, int | float | str]] = [
        {
            "text": word,
            "confidence": confidence,
            "left": index * 20,
            "top": 0,
            "width": 18,
            "height": 10,
        }
        for index, word in enumerate(words)
    ]
    return _OCRAttempt(
        psm=psm,
        text=text,
        word_boxes=boxes,
        confidence_statistics=_ocr_confidence_statistics(boxes, 60.0),
    )


def test_retry_selection_does_not_certify_divergent_high_confidence_text() -> None:
    selected, confidence, selection = _select_ocr_attempt(
        [
            _attempt(3, "alpha beta gamma delta", 96.0),
            _attempt(4, "red green blue yellow", 96.0),
            _attempt(11, "circle square triangle hexagon", 96.0),
        ],
        minimum_confidence=60.0,
    )

    assert selected.text
    assert confidence == pytest.approx(59.99)
    assert selection["reliable"] is False
    assert selection["reason"] == "insufficient_coverage_or_consensus"


def test_region_ocr_retries_low_configured_psm_and_selects_consensus(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    image_path = tmp_path / "region.png"
    Image.new("RGB", (200, 150), "white").save(image_path)

    def tsv(text: str, confidence: float) -> str:
        header = (
            "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
            "left\ttop\twidth\theight\tconf\ttext\n"
        )
        rows = [
            f"5\t1\t1\t1\t1\t{index}\t{10 * index}\t10\t8\t10\t{confidence}\t{word}"
            for index, word in enumerate(text.split(), start=1)
        ]
        return header + "\n".join(rows) + "\n"

    def fake_run(command: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        if "--version" in command:
            return subprocess.CompletedProcess(command, 0, "tesseract 5.test\n", "")
        psm = int(command[command.index("--psm") + 1])
        if psm == 6:
            output = tsv("uncertain configured output", 35.0)
        else:
            output = tsv("stable synthetic raster instructions", 94.0 - (psm == 11))
        return subprocess.CompletedProcess(command, 0, output, "")

    monkeypatch.setattr("legiverted.ocr_regions.shutil.which", lambda _name: "tesseract")
    monkeypatch.setattr("legiverted.ocr_regions.subprocess.run", fake_run)

    text, confidence, version, parameters = _run_region_ocr(image_path, OCRConfig())

    assert text == "stable synthetic raster instructions"
    assert confidence is not None and confidence >= 60.0
    assert version == "tesseract 5.test"
    assert parameters["selection"]["reliable"] is True
    assert parameters["selection"]["reason"] == "coverage_and_text_consensus"
    assert parameters["selection"]["attempted_psms"] == [6, 3, 4, 11]
    assert parameters["psm"] in {3, 4}
    assert len(parameters["attempts"]) == 4


def _three_panel_infographic(path: Path) -> None:
    image = Image.new("RGB", (600, 240), "white")
    drawing = ImageDraw.Draw(image)
    for separator in (180, 410):
        for top in range(0, 240, 24):
            drawing.line((separator, top, separator, min(top + 14, 239)), fill="black", width=3)
    for left, right in ((20, 155), (210, 380), (440, 575)):
        drawing.rectangle((left, 35, right, 65), outline="black", width=2)
        drawing.rectangle((left, 105, right, 135), outline="black", width=2)
    image.save(path)


def test_vertical_projection_detects_three_conservative_panel_segments(
    tmp_path: Path,
) -> None:
    image_path = tmp_path / "panels.png"
    _three_panel_infographic(image_path)

    segments, diagnostics = _detect_vertical_panel_segments(image_path)

    assert len(segments) == 3
    assert segments[0].x0 == 0
    assert segments[-1].x1 == 600
    assert segments[0].x1 < segments[1].x0 < segments[1].x1 < segments[2].x0
    assert diagnostics["reason"] == "panel_layout_detected"
    assert diagnostics["separator_confidence"] >= 0.35


def test_unreliable_whole_infographic_uses_reliable_segment_consensus(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    image_path = tmp_path / "panels.png"
    _three_panel_infographic(image_path)

    def fake_attempt(
        _executable: str,
        attempt_path: Path,
        _config: OCRConfig,
        psm: int,
    ) -> _OCRAttempt:
        with Image.open(attempt_path) as image:
            width = image.width
        if width > 500:
            whole_text = {
                6: "alpha beta gamma delta",
                3: "red green blue yellow",
                4: "circle square triangle hexagon",
                11: "north south east west",
            }[psm]
            return _attempt(psm, whole_text, 35.0 if psm == 6 else 96.0)
        panel = attempt_path.stem.rsplit("-", 1)[-1]
        return _attempt(psm, f"panel {panel} reliable synthetic content", 92.0)

    monkeypatch.setattr("legiverted.ocr_regions.shutil.which", lambda _name: "tesseract")
    monkeypatch.setattr("legiverted.ocr_regions._tesseract_version", lambda _path: "5.test")
    monkeypatch.setattr("legiverted.ocr_regions._run_tesseract_attempt", fake_attempt)

    text, confidence, _version, parameters = _run_region_ocr(image_path, OCRConfig())

    assert text.splitlines() == [
        "panel 001 reliable synthetic content",
        "panel 002 reliable synthetic content",
        "panel 003 reliable synthetic content",
    ]
    assert confidence is not None and confidence >= 60.0
    assert parameters["selection"]["reliable"] is True
    assert parameters["selection"]["strategy"] == "vertical_panel_segmentation"
    segmentation = parameters["segmentation"]
    assert segmentation["accepted"] is True
    assert len(segmentation["segment_results"]) == 3
    word_boxes = parameters["word_boxes"]
    first_word_left = [word_boxes[index]["left"] for index in (0, 5, 10)]
    assert first_word_left[0] < first_word_left[1] < first_word_left[2]


def test_panel_segmentation_keeps_residual_risk_when_one_panel_is_unreliable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    image_path = tmp_path / "panels.png"
    _three_panel_infographic(image_path)

    def fake_attempt(
        _executable: str,
        attempt_path: Path,
        _config: OCRConfig,
        psm: int,
    ) -> _OCRAttempt:
        with Image.open(attempt_path) as image:
            width = image.width
        if width > 500:
            return _attempt(psm, f"whole divergent mode {psm}", 45.0)
        panel = attempt_path.stem.rsplit("-", 1)[-1]
        confidence = 35.0 if panel == "002" else 92.0
        return _attempt(psm, f"panel {panel} synthetic content here", confidence)

    monkeypatch.setattr("legiverted.ocr_regions.shutil.which", lambda _name: "tesseract")
    monkeypatch.setattr("legiverted.ocr_regions._tesseract_version", lambda _path: "5.test")
    monkeypatch.setattr("legiverted.ocr_regions._run_tesseract_attempt", fake_attempt)

    _text, confidence, _version, parameters = _run_region_ocr(image_path, OCRConfig())

    assert confidence is not None and confidence < 60.0
    assert parameters["selection"]["reliable"] is False
    assert parameters["segmentation"]["accepted"] is False
    assert parameters["segmentation"]["reason"] == "one_or_more_panel_segments_unreliable"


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


def test_duplicate_raster_placements_are_merged_and_native_resolution_is_explicit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "duplicate.pdf"
    _mixed_raster_pdf(source)
    native_text = "SYNTHETIC RASTER INSTRUCTIONS"
    page = PageRecord(
        page_index=0,
        page_number=1,
        width=600,
        height=800,
        raw_text=native_text,
        normalized_text=native_text,
        character_count=len(native_text),
        blocks=[
            TextBlock(
                block_id="P0001-B0001",
                page_number=1,
                block_index=1,
                bbox=BoundingBox(x0=70, y0=125, x1=430, y1=170),
                text=native_text,
            )
        ],
    )
    first = EmbeddedImageRecord(
        image_id="IMG-FIRST",
        sha256="a" * 64,
        extension="png",
        width=600,
        height=360,
        page_numbers=[1],
        bboxes_by_page={"1": [[50, 100, 550, 500]]},
        path="figures/first.png",
    )
    second = EmbeddedImageRecord(
        image_id="IMG-SECOND",
        sha256="b" * 64,
        extension="png",
        width=600,
        height=360,
        page_numbers=[1],
        bboxes_by_page={"1": [[50.2, 100.1, 550.1, 500.2]]},
        path="figures/second.png",
    )
    calls = 0

    def fake_ocr(_image_path: Path, _config: OCRConfig) -> tuple[str, float, str, dict[str, Any]]:
        nonlocal calls
        calls += 1
        return native_text, 96.0, "tesseract-test", {"psm": 6, "word_boxes": []}

    monkeypatch.setattr("legiverted.ocr_regions.shutil.which", lambda _name: "tesseract")
    monkeypatch.setattr("legiverted.ocr_regions._tesseract_version", lambda _path: "5.test")
    monkeypatch.setattr("legiverted.ocr_regions._run_region_ocr", fake_ocr)

    records = detect_and_ocr_raster_regions(
        source,
        [page],
        [second, first],
        tmp_path / "regions",
        tmp_path,
        OCRConfig(raster_min_area_ratio=0.1, preprocess=False, cache_enabled=False),
    )

    assert calls == 1
    assert len(records) == 1
    record = records[0]
    assert record.source_asset_ids == ["IMG-FIRST", "IMG-SECOND"]
    assert record.ocr_succeeded is False
    assert record.text == ""
    assert record.parameters["outcome"] == "resolved_by_native_text"
    assert record.parameters["residual_risk"] is False
    assert record.parameters["usable_for_semantics"] is False
    assert record.parameters["detection"]["overlapping_native_block_ids"] == ["P0001-B0001"]
    source_region = record.parameters["source_region"]
    assert source_region["physical_page"] == 1
    assert source_region["source_asset_sha256"] == {
        "IMG-FIRST": "a" * 64,
        "IMG-SECOND": "b" * 64,
    }
    assert source_region["crop_sha256"] == record.source_image_sha256
