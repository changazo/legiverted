from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from contextlib import suppress
from difflib import SequenceMatcher
from pathlib import Path

import pymupdf
from PIL import Image, ImageFilter, ImageOps

from legiverted.models import (
    BoundingBox,
    EmbeddedImageRecord,
    OCRConfig,
    OCRRegionRecord,
    OCRWordRecord,
    PageRecord,
)
from legiverted.utils import atomic_write_json, relative_posix, sha256_file


def _intersection_area(left: BoundingBox, right: BoundingBox) -> float:
    width = max(0.0, min(left.x1, right.x1) - max(left.x0, right.x0))
    height = max(0.0, min(left.y1, right.y1) - max(left.y0, right.y0))
    return width * height


def _normalized_similarity(left: str, right: str) -> float:
    def clean(value: str) -> str:
        return re.sub(r"\W+", " ", value.casefold()).strip()

    clean_left, clean_right = clean(left), clean(right)
    if not clean_left or not clean_right:
        return 0.0
    return SequenceMatcher(None, clean_left, clean_right).ratio()


def _tesseract_version(executable: str) -> str | None:
    try:
        result = subprocess.run(
            [executable, "--version"],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    first_line = (result.stdout or result.stderr).splitlines()
    return first_line[0].strip() if first_line else None


def _run_region_ocr(
    image_path: Path, config: OCRConfig
) -> tuple[str, float | None, str | None, dict[str, object]]:
    executable = shutil.which("tesseract")
    parameters: dict[str, object] = {
        "psm": config.raster_psm,
        "languages": list(config.languages),
        "format": "tsv",
    }
    if executable is None:
        return "", None, None, parameters
    command = [
        executable,
        str(image_path),
        "stdout",
        "-l",
        "+".join(config.languages),
        "--psm",
        str(config.raster_psm),
        "tsv",
    ]
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        parameters["error"] = str(exc)
        return "", None, _tesseract_version(executable), parameters
    if result.returncode != 0:
        parameters["exit_code"] = result.returncode
        parameters["error"] = result.stderr.strip()[-500:]
        return "", None, _tesseract_version(executable), parameters

    words, confidences, word_boxes = _parse_tesseract_tsv_detailed(result.stdout)
    parameters["word_boxes"] = word_boxes
    mean_confidence = sum(confidences) / len(confidences) if confidences else None
    return " ".join(words), mean_confidence, _tesseract_version(executable), parameters


def _parse_tesseract_tsv(value: str) -> tuple[list[str], list[float]]:
    """Parse Tesseract TSV literally so quotes in OCR text cannot join rows."""

    words, confidences, _boxes = _parse_tesseract_tsv_detailed(value)
    return words, confidences


def _parse_tesseract_tsv_detailed(
    value: str,
) -> tuple[list[str], list[float], list[dict[str, int | float | str]]]:
    words: list[str] = []
    confidences: list[float] = []
    boxes: list[dict[str, int | float | str]] = []
    for line in value.splitlines()[1:]:
        columns = line.split("\t", 11)
        if len(columns) != 12 or columns[0] != "5":
            continue
        text = columns[11].strip()
        try:
            confidence = float(columns[10])
        except ValueError:
            confidence = -1.0
        if text:
            words.append(text)
            with suppress(ValueError):
                boxes.append(
                    {
                        "text": text,
                        "confidence": confidence if confidence >= 0 else -1.0,
                        "left": int(columns[6]),
                        "top": int(columns[7]),
                        "width": int(columns[8]),
                        "height": int(columns[9]),
                    }
                )
        if confidence >= 0:
            confidences.append(confidence)
    return words, confidences, boxes


def _preprocess_image(image_path: Path, config: OCRConfig) -> tuple[Path, dict[str, object]]:
    parameters: dict[str, object] = {
        "enabled": config.preprocess,
        "scale": config.preprocess_scale,
        "autocontrast": config.preprocess_autocontrast,
        "sharpen": config.preprocess_sharpen,
    }
    if not config.preprocess:
        return image_path, parameters
    target = image_path.with_name(image_path.stem + "-preprocessed.png")
    with Image.open(image_path) as source:
        processed = source.convert("L")
        if config.preprocess_autocontrast:
            processed = ImageOps.autocontrast(processed)
        if config.preprocess_scale != 1.0:
            size = (
                max(1, round(processed.width * config.preprocess_scale)),
                max(1, round(processed.height * config.preprocess_scale)),
            )
            processed = processed.resize(size, Image.Resampling.LANCZOS)
        if config.preprocess_sharpen:
            processed = processed.filter(ImageFilter.SHARPEN)
        processed.save(target, format="PNG", optimize=False)
        parameters["output_pixels"] = [processed.width, processed.height]
    return target, parameters


def _ocr_cache_key(
    image_sha256: str,
    config: OCRConfig,
    engine_version: str | None,
    preprocessing: dict[str, object],
) -> str:
    payload = {
        "cache_version": 1,
        "image_sha256": image_sha256,
        "engine": "tesseract",
        "engine_version": engine_version,
        "languages": config.languages,
        "psm": config.raster_psm,
        "preprocessing": preprocessing,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def detect_and_ocr_raster_regions(
    source_pdf: Path,
    pages: list[PageRecord],
    images: list[EmbeddedImageRecord],
    output_dir: Path,
    output_root: Path,
    config: OCRConfig,
    *,
    cache_dir: Path | None = None,
) -> list[OCRRegionRecord]:
    """Detect text-bearing raster risk without modifying native evidence text."""

    if not config.raster_regions:
        return []
    placements: list[tuple[int, str, BoundingBox, int]] = []
    for image in images:
        pixel_area = image.width * image.height
        for page_key, boxes in image.bboxes_by_page.items():
            for box in boxes:
                placements.append(
                    (
                        int(page_key),
                        image.image_id,
                        BoundingBox(x0=box[0], y0=box[1], x1=box[2], y1=box[3]),
                        pixel_area,
                    )
                )

    output_dir.mkdir(parents=True, exist_ok=True)
    records: list[OCRRegionRecord] = []
    with pymupdf.open(source_pdf) as document:
        for page_number, image_id, bbox, pixel_area in placements:
            if page_number < 1 or page_number > len(pages):
                continue
            page_record = pages[page_number - 1]
            page_area = max(1.0, page_record.width * page_record.height)
            bbox_area = max(0.0, (bbox.x1 - bbox.x0) * (bbox.y1 - bbox.y0))
            image_area_ratio = bbox_area / page_area
            overlapping_blocks = [
                block
                for block in page_record.blocks
                if block.block_type == "text" and _intersection_area(block.bbox, bbox) > 0
            ]
            overlapping_text = " ".join(block.text for block in overlapping_blocks if block.text)
            overlapping_chars = len(overlapping_text.strip())
            # Text-bearing screenshots include both document-like rectangles
            # and wide, shallow prompt/code strips.  The latter previously
            # escaped detection despite carrying hundreds of raster glyphs.
            aspect_ratio = (bbox.x1 - bbox.x0) / max(1.0, bbox.y1 - bbox.y0)
            screenshot_like = (
                pixel_area >= config.raster_min_pixel_area and 0.15 <= aspect_ratio <= 10.0
            )
            risky = (
                image_area_ratio >= config.raster_min_area_ratio
                and screenshot_like
                and overlapping_chars <= config.raster_max_overlapping_native_chars
            )
            if not risky:
                continue

            risk_score = min(
                1.0,
                0.45 + min(0.35, image_area_ratio) + (0.2 if overlapping_chars < 40 else 0.1),
            )
            region_id = f"P{page_number:04d}-OCRR{len(records) + 1:04d}"
            page = document[page_number - 1]
            clip = pymupdf.Rect(*bbox.as_list()) & page.rect
            image_path = output_dir / f"{region_id.lower()}.png"
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(3, 3), clip=clip, alpha=False)
            pixmap.save(image_path)

            source_image_sha256 = sha256_file(image_path)
            preprocessing: dict[str, object] = {"enabled": False}
            cache_key: str | None = None
            cache_hit = False
            word_records: list[OCRWordRecord] = []
            if config.enabled:
                ocr_input, preprocessing = _preprocess_image(image_path, config)
                executable = shutil.which("tesseract")
                installed_version = _tesseract_version(executable) if executable else None
                cache_key = _ocr_cache_key(
                    source_image_sha256, config, installed_version, preprocessing
                )
                active_cache = cache_dir or output_root / ".legiverted-cache" / "ocr"
                cache_path = active_cache / f"{cache_key}.json"
                cached: dict[str, object] | None = None
                if config.cache_enabled and cache_path.is_file():
                    try:
                        loaded = json.loads(cache_path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        loaded = None
                    if isinstance(loaded, dict) and loaded.get("text"):
                        cached = loaded
                if cached is not None:
                    text = str(cached.get("text") or "")
                    raw_confidence = cached.get("confidence")
                    confidence = (
                        float(raw_confidence) if isinstance(raw_confidence, (int, float)) else None
                    )
                    version = str(cached.get("engine_version") or installed_version or "") or None
                    raw_parameters = cached.get("parameters")
                    parameters = dict(raw_parameters) if isinstance(raw_parameters, dict) else {}
                    cache_hit = True
                else:
                    text, confidence, version, parameters = _run_region_ocr(ocr_input, config)
                    if (
                        config.cache_enabled
                        and text
                        and confidence is not None
                        and confidence >= config.raster_min_confidence
                    ):
                        atomic_write_json(
                            cache_path,
                            {
                                "text": text,
                                "confidence": confidence,
                                "engine_version": version,
                                "parameters": parameters,
                            },
                        )
                try:
                    with Image.open(ocr_input) as processed_image:
                        pixel_width, pixel_height = processed_image.size
                except OSError:
                    pixel_width = pixel_height = 0
                raw_word_boxes = parameters.get("word_boxes", [])
                if config.keep_word_boxes and isinstance(raw_word_boxes, list):
                    for raw_word in raw_word_boxes:
                        if not isinstance(raw_word, dict) or not raw_word.get("text"):
                            continue
                        try:
                            left = float(raw_word["left"])
                            top = float(raw_word["top"])
                            width = float(raw_word["width"])
                            height = float(raw_word["height"])
                        except (KeyError, TypeError, ValueError):
                            continue
                        if pixel_width <= 0 or pixel_height <= 0:
                            continue
                        word_records.append(
                            OCRWordRecord(
                                text=str(raw_word["text"]),
                                confidence=(
                                    float(raw_word["confidence"])
                                    if isinstance(raw_word.get("confidence"), (int, float))
                                    else None
                                ),
                                bbox=BoundingBox(
                                    x0=bbox.x0 + left / pixel_width * (bbox.x1 - bbox.x0),
                                    y0=bbox.y0 + top / pixel_height * (bbox.y1 - bbox.y0),
                                    x1=bbox.x0 + (left + width) / pixel_width * (bbox.x1 - bbox.x0),
                                    y1=bbox.y0
                                    + (top + height) / pixel_height * (bbox.y1 - bbox.y0),
                                ),
                            )
                        )
                if ocr_input != image_path:
                    ocr_input.unlink(missing_ok=True)
            else:
                text, confidence, version = "", None, None
                parameters = {
                    "psm": config.raster_psm,
                    "languages": list(config.languages),
                    "disabled_by_configuration": True,
                }
            parameters["detection"] = {
                "aspect_ratio": aspect_ratio,
                "image_area_ratio": image_area_ratio,
                "pixel_area": pixel_area,
                "overlapping_native_chars": overlapping_chars,
            }
            succeeded = bool(text)
            duplicate_native = succeeded and _normalized_similarity(text, overlapping_text) >= 0.82
            parameters["native_text_duplicate_suppressed"] = duplicate_native
            if duplicate_native:
                text = ""
                word_records = []
            low_confidence = confidence is None or confidence < config.raster_min_confidence
            records.append(
                OCRRegionRecord(
                    region_id=region_id,
                    page_number=page_number,
                    bbox=bbox,
                    source="embedded_image",
                    source_asset_ids=[image_id],
                    image_area_ratio=image_area_ratio,
                    overlapping_native_chars=overlapping_chars,
                    risk_score=risk_score,
                    screenshot_like=screenshot_like,
                    ocr_attempted=(config.enabled and shutil.which("tesseract") is not None),
                    ocr_succeeded=succeeded,
                    text=text,
                    engine="tesseract" if shutil.which("tesseract") else None,
                    engine_version=version,
                    languages=list(config.languages),
                    confidence=confidence,
                    parameters=parameters,
                    words=word_records,
                    image_path=relative_posix(image_path, output_root),
                    low_confidence=low_confidence,
                    cache_key=cache_key,
                    cache_hit=cache_hit,
                    source_image_sha256=source_image_sha256,
                    preprocessing=preprocessing,
                )
            )
    return records
