from __future__ import annotations

import json
import os
from pathlib import Path

import pymupdf
import pytest

from legiverted.extract.docling_extractor import docling_available
from legiverted.pipeline import process_pdf

RUN_LOCAL_CLASSIFIER = os.environ.get("LEGIVERTED_RUN_DOCLING_PICTURE_CLASSIFICATION") == "1"


@pytest.mark.skipif(
    not RUN_LOCAL_CLASSIFIER or not docling_available(),
    reason=(
        "Set LEGIVERTED_RUN_DOCLING_PICTURE_CLASSIFICATION=1 with local Docling "
        "classifier assets available to run this opt-in integration test."
    ),
)
def test_local_docling_picture_classification_is_imported(tmp_path: Path) -> None:
    image_module = pytest.importorskip("PIL.Image")
    draw_module = pytest.importorskip("PIL.ImageDraw")
    image_path = tmp_path / "synthetic-chart.png"
    image = image_module.new("RGB", (640, 360), "white")
    draw = draw_module.Draw(image)
    draw.rectangle((45, 24, 620, 325), outline="black", width=3)
    for offset in range(0, 5):
        y = 290 - offset * 55
        draw.line((70, y, 590, y), fill="#d0d7de", width=2)
    draw.line((70, 35, 70, 290), fill="black", width=5)
    draw.line((70, 290, 600, 290), fill="black", width=5)
    bar_colors = ["#2563eb", "#16a34a", "#f97316", "#7c3aed", "#dc2626"]
    bar_heights = [72, 132, 104, 205, 165]
    points: list[tuple[int, int]] = []
    for index, (color, height) in enumerate(zip(bar_colors, bar_heights, strict=True)):
        x0 = 105 + index * 96
        draw.rectangle((x0, 290 - height, x0 + 52, 290), fill=color, outline="black")
        points.append((x0 + 26, 270 - height))
    draw.line(points, fill="#111827", width=5, joint="curve")
    for point in points:
        draw.ellipse((point[0] - 6, point[1] - 6, point[0] + 6, point[1] + 6), fill="black")
    image.save(image_path)

    source_pdf = tmp_path / "synthetic-picture.pdf"
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 72), "Synthetic local picture-classification fixture", fontsize=16)
    page.insert_image(pymupdf.Rect(72, 130, 540, 450), filename=str(image_path))
    page.insert_text((72, 470), "Figure 1. Synthetic grouped chart fixture.", fontsize=10)
    document.save(source_pdf)
    document.close()

    result = process_pdf(
        source_pdf,
        output_root=tmp_path / "output",
        profile="academic",
        disable_ocr=True,
        disable_grobid=True,
        command=["legiverted", "process", source_pdf.name, "--profile", "academic"],
    )

    assert result.output_dir is not None
    output_dir = Path(result.output_dir)
    coverage = json.loads(
        (output_dir / "extractors" / "docling" / "coverage.json").read_text(encoding="utf-8")
    )
    options = coverage["configuration"]["pipeline_options"]
    assert options["do_picture_classification"] is True
    assert options["generate_picture_images"] is False
    assert options["do_picture_description"] is False
    assert options["do_chart_extraction"] is False
    assert coverage["complete"] is True
    assert coverage["conversion_status"] == "success"
    stage = coverage["enrichment_status"]["stages"]["picture_classification"]
    assert stage["status"] == "success"
    assert stage["detected_count"] >= 1
    assert stage["completed_count"] == stage["detected_count"]
    assert stage["unresolved_count"] == 0

    classification_path = output_dir / "structured" / "picture_classifications.jsonl"
    records = [
        json.loads(line)
        for line in classification_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert records
    assert all(record["source_element_id"] for record in records)
    assert all(record["source_provenance"] for record in records)
    assert all(record["picture_classifications"] for record in records)
    assert all(record["raw_asset_id"] for record in records)
    assert all(record["provenance_resolved"] is True for record in records)
    assert all(
        "@" in prediction["classifier_id"]
        for record in records
        for prediction in record["picture_classifications"]
    )
