from __future__ import annotations

import importlib.metadata
import importlib.util
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pymupdf

from legiverted.exceptions import DependencyUnavailableError, ProcessingError
from legiverted.models import ToolStatus
from legiverted.utils import relative_posix, write_json, write_jsonl


def docling_available() -> bool:
    return importlib.util.find_spec("docling") is not None


def _walk(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _bbox_from_prov(prov: dict[str, Any], page_height: float) -> tuple[float, float, float, float] | None:
    bbox = prov.get("bbox")
    if not isinstance(bbox, dict):
        return None
    left_raw = bbox.get("l", bbox.get("left"))
    right_raw = bbox.get("r", bbox.get("right"))
    top_raw = bbox.get("t", bbox.get("top"))
    bottom_raw = bbox.get("b", bbox.get("bottom"))
    if any(value is None for value in (left_raw, right_raw, top_raw, bottom_raw)):
        return None
    assert left_raw is not None
    assert right_raw is not None
    assert top_raw is not None
    assert bottom_raw is not None
    try:
        left = float(left_raw)
        right = float(right_raw)
        top = float(top_raw)
        bottom = float(bottom_raw)
    except (TypeError, ValueError):
        return None
    origin = str(prov.get("coord_origin", bbox.get("coord_origin", "TOPLEFT"))).upper()
    if "BOTTOM" in origin:
        y0 = page_height - top
        y1 = page_height - bottom
        top, bottom = min(y0, y1), max(y0, y1)
    else:
        top, bottom = min(top, bottom), max(top, bottom)
    return left, top, right, bottom


def _materialize_visual_items(
    doc_dict: dict[str, Any], source_pdf: Path, output_root: Path, figures_dir: Path, tables_dir: Path
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    figure_rows: list[dict[str, Any]] = []
    table_rows: list[dict[str, Any]] = []
    counters = {"picture": 0, "table": 0}

    with pymupdf.open(source_pdf) as document:
        for node in _walk(doc_dict):
            label = str(node.get("label", "")).lower()
            if label not in {"picture", "table"}:
                continue
            prov_list = node.get("prov")
            if not isinstance(prov_list, list) or not prov_list:
                continue
            prov = prov_list[0]
            if not isinstance(prov, dict):
                continue
            page_no = prov.get("page_no")
            if page_no is None:
                continue
            try:
                page_number = int(page_no)
            except (TypeError, ValueError):
                continue
            if page_number < 1 or page_number > len(document):
                continue
            page = document[page_number - 1]
            bbox = _bbox_from_prov(prov, float(page.rect.height))
            if bbox is None:
                continue
            rect = pymupdf.Rect(*bbox) & page.rect
            if rect.is_empty or rect.width < 1 or rect.height < 1:
                continue
            counters[label] += 1
            item_id = f"DOCLING-{label.upper()}-{counters[label]:04d}"
            destination_dir = figures_dir if label == "picture" else tables_dir
            target = destination_dir / f"{item_id.lower()}.png"
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), clip=rect, alpha=False)
            pixmap.save(target)
            row = {
                "item_id": item_id,
                "source": "docling_provenance_crop",
                "label": label,
                "page_number": page_number,
                "bbox": [float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)],
                "path": relative_posix(target, output_root),
                "self_ref": node.get("self_ref"),
                "text": node.get("text"),
                "captions": node.get("captions"),
            }
            if label == "picture":
                figure_rows.append(row)
            else:
                table_rows.append(row)
    return figure_rows, table_rows


def run_docling(
    input_pdf: Path,
    extractor_dir: Path,
    output_root: Path,
    figures_dir: Path,
    tables_dir: Path,
    *,
    enabled: bool,
    required: bool,
) -> tuple[ToolStatus, list[dict[str, Any]], list[dict[str, Any]]]:
    available = docling_available()
    status = ToolStatus(name="docling", enabled=enabled, available=available, required=required)
    if not enabled:
        status.detail = "disabled by configuration"
        return status, [], []
    if not available:
        status.detail = "Docling is not installed. Run scripts/install_full.sh or install requirements/docling.txt."
        if required:
            raise DependencyUnavailableError(status.detail)
        return status, [], []

    try:
        status.version = importlib.metadata.version("docling")
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption

        pipeline_options = PdfPipelineOptions()
        # Legiverted conditionally produces an OCR-enriched derivative before this
        # optional structural pass. Re-running Docling OCR wastes memory on
        # born-digital PDFs and can exhaust the native parser on Windows.
        pipeline_options.do_ocr = False
        converter = DocumentConverter(
            format_options={
                InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options),
            }
        )
        result = converter.convert(input_pdf)
        document = result.document
        doc_dict = document.export_to_dict()
        markdown = document.export_to_markdown()
        extractor_dir.mkdir(parents=True, exist_ok=True)
        write_json(extractor_dir / "document.json", doc_dict)
        (extractor_dir / "document.md").write_text(markdown, encoding="utf-8", newline="\n")
        figures, tables = _materialize_visual_items(
            doc_dict, input_pdf, output_root, figures_dir, tables_dir
        )
        write_jsonl(extractor_dir / "figures.jsonl", figures)
        write_jsonl(extractor_dir / "tables.jsonl", tables)
        status.executed = True
        status.detail = f"Exported Docling JSON/Markdown and materialized {len(figures)} figures and {len(tables)} tables."
        return status, figures, tables
    except Exception as exc:
        status.detail = f"Docling failed: {exc}"
        if required:
            raise ProcessingError(status.detail) from exc
        return status, [], []
