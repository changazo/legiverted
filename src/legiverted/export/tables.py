from __future__ import annotations

import csv
import html
import io
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from legiverted.utils import write_json

BBox = tuple[float, float, float, float]


@dataclass(frozen=True)
class TableCell:
    row: int
    column: int
    text: str
    row_span: int = 1
    column_span: int = 1
    column_header: bool = False
    row_header: bool = False
    bbox: BBox | None = None
    confidence: float | None = None
    derived_from_ocr: bool = False

    def __post_init__(self) -> None:
        if self.row < 0 or self.column < 0:
            raise ValueError("Table cell coordinates must be zero-based non-negative integers.")
        if self.row_span < 1 or self.column_span < 1:
            raise ValueError("Table cell spans must be positive integers.")

    def as_dict(self) -> dict[str, Any]:
        return {
            "row": self.row,
            "column": self.column,
            "text": self.text,
            "row_span": self.row_span,
            "column_span": self.column_span,
            "column_header": self.column_header,
            "row_header": self.row_header,
            "bbox": list(self.bbox) if self.bbox is not None else None,
            "confidence": self.confidence,
            "derived_from_ocr": self.derived_from_ocr,
        }


@dataclass(frozen=True)
class TableCropMetadata:
    page_number: int
    bbox: BBox
    path: str
    source: str
    dpi: int | None = None
    sha256: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "page_number": self.page_number,
            "bbox": list(self.bbox),
            "path": self.path,
            "source": self.source,
            "dpi": self.dpi,
            "sha256": self.sha256,
        }


@dataclass(frozen=True)
class CanonicalTable:
    table_id: str
    page_number: int
    bbox: BBox
    cells: tuple[TableCell, ...]
    row_count: int
    column_count: int
    caption: str | None = None
    caption_id: str | None = None
    caption_bbox: BBox | None = None
    source_provenance: tuple[dict[str, Any], ...] = ()
    confidence: float = 0.0
    structural_warnings: tuple[str, ...] = ()
    crop: TableCropMetadata | None = None

    def __post_init__(self) -> None:
        if not self.table_id:
            raise ValueError("A canonical table requires a stable table_id.")
        if self.page_number < 1:
            raise ValueError("page_number is one-based and must be positive.")
        if self.row_count < 1 or self.column_count < 1:
            raise ValueError("A canonical table must have at least one row and one column.")
        _validate_cells(self.cells, self.row_count, self.column_count)

    @property
    def rectangular(self) -> bool:
        return _is_rectangular(self.cells, self.row_count, self.column_count)

    def as_dict(self) -> dict[str, Any]:
        return {
            "canonical_table_id": self.table_id,
            "page_number": self.page_number,
            "bbox": list(self.bbox),
            "caption": self.caption,
            "caption_id": self.caption_id,
            "caption_bbox": list(self.caption_bbox) if self.caption_bbox is not None else None,
            "row_count": self.row_count,
            "column_count": self.column_count,
            "cells": [cell.as_dict() for cell in sorted(self.cells, key=_cell_sort_key)],
            "rectangular": self.rectangular,
            "source_provenance": list(self.source_provenance),
            "confidence": self.confidence,
            "structural_warnings": list(self.structural_warnings),
            "crop": self.crop.as_dict() if self.crop is not None else None,
        }


@dataclass(frozen=True)
class TableExportPaths:
    json_path: Path
    markdown_path: Path
    html_path: Path
    csv_path: Path | None

    def as_dict(self) -> dict[str, str | None]:
        return {
            "json": self.json_path.as_posix(),
            "markdown": self.markdown_path.as_posix(),
            "html": self.html_path.as_posix(),
            "csv": self.csv_path.as_posix() if self.csv_path is not None else None,
        }


@dataclass
class _HTMLTableParserState:
    # Small state holder used by callers/tests that need deterministic output;
    # kept internal so exporting does not depend on an HTML parsing package.
    occupied: set[tuple[int, int]] = field(default_factory=set)


def _cell_sort_key(cell: TableCell) -> tuple[int, int, str]:
    return cell.row, cell.column, cell.text


def _as_bbox(value: Any) -> BBox | None:
    if isinstance(value, Mapping):
        values = (
            value.get("x0", value.get("l", value.get("left"))),
            value.get("y0", value.get("t", value.get("top"))),
            value.get("x1", value.get("r", value.get("right"))),
            value.get("y1", value.get("b", value.get("bottom"))),
        )
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)) and len(value) == 4:
        values = tuple(value)
    else:
        return None
    if any(value is None for value in values):
        return None
    try:
        x0, y0, x1, y1 = (float(value) for value in values)
    except (TypeError, ValueError):
        return None
    if x1 <= x0 or y1 <= y0:
        return None
    return x0, y0, x1, y1


def _validate_cells(cells: Sequence[TableCell], row_count: int, column_count: int) -> None:
    occupied: dict[tuple[int, int], TableCell] = {}
    for cell in cells:
        if cell.row + cell.row_span > row_count or cell.column + cell.column_span > column_count:
            raise ValueError(
                f"Cell at ({cell.row}, {cell.column}) extends beyond the declared table dimensions."
            )
        for row in range(cell.row, cell.row + cell.row_span):
            for column in range(cell.column, cell.column + cell.column_span):
                previous = occupied.get((row, column))
                if previous is not None:
                    raise ValueError(
                        "Overlapping canonical cells at "
                        f"({row}, {column}): ({previous.row}, {previous.column}) and "
                        f"({cell.row}, {cell.column})."
                    )
                occupied[(row, column)] = cell


def _is_rectangular(cells: Sequence[TableCell], row_count: int, column_count: int) -> bool:
    if any(cell.row_span != 1 or cell.column_span != 1 for cell in cells):
        return False
    coordinates = {(cell.row, cell.column) for cell in cells}
    return coordinates == {
        (row, column) for row in range(row_count) for column in range(column_count)
    }


def build_table_crop_metadata(
    *,
    page_number: int,
    bbox: BBox | Sequence[float],
    path: str | Path,
    source: str,
    dpi: int | None = None,
    sha256: str | None = None,
) -> TableCropMetadata:
    """Build a validated, JSON-ready link to a visual table crop.

    ``path`` should normally be relative to the document output root. This
    helper deliberately does not read, copy, or mutate the underlying image.
    """

    parsed_bbox = _as_bbox(bbox)
    if parsed_bbox is None:
        raise ValueError("A table crop requires a non-empty four-coordinate bounding box.")
    if page_number < 1:
        raise ValueError("Table crop page_number must be positive.")
    if dpi is not None and dpi < 1:
        raise ValueError("Table crop DPI must be positive when supplied.")
    normalized_path = path.as_posix() if isinstance(path, Path) else str(path).replace("\\", "/")
    return TableCropMetadata(
        page_number=page_number,
        bbox=parsed_bbox,
        path=normalized_path,
        source=source,
        dpi=dpi,
        sha256=sha256,
    )


def _cell_from_docling(raw: Mapping[str, Any], default_row: int, default_column: int) -> TableCell:
    start_row = raw.get("start_row_offset_idx", default_row)
    start_column = raw.get("start_col_offset_idx", default_column)
    end_row = raw.get("end_row_offset_idx")
    end_column = raw.get("end_col_offset_idx")
    try:
        row = int(start_row)
        column = int(start_column)
        row_span = int(raw.get("row_span", int(end_row) - row if end_row is not None else 1))
        column_span = int(
            raw.get("col_span", int(end_column) - column if end_column is not None else 1)
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("Docling table cell has invalid coordinates or spans.") from exc
    confidence_value = raw.get("confidence")
    try:
        confidence = float(confidence_value) if confidence_value is not None else None
    except (TypeError, ValueError):
        confidence = None
    return TableCell(
        row=row,
        column=column,
        text=str(raw.get("text", "")),
        row_span=row_span,
        column_span=column_span,
        column_header=bool(raw.get("column_header", False)),
        row_header=bool(raw.get("row_header", False)),
        bbox=_as_bbox(raw.get("bbox")),
        confidence=confidence,
        derived_from_ocr=bool(raw.get("derived_from_ocr", False)),
    )


def cells_from_docling_grid(grid: Sequence[Sequence[Mapping[str, Any]]]) -> tuple[TableCell, ...]:
    """Convert Docling's repeated span grid into one record per logical cell."""

    cells: dict[tuple[int, int, int, int], TableCell] = {}
    for row_index, raw_row in enumerate(grid):
        for column_index, raw_cell in enumerate(raw_row):
            cell = _cell_from_docling(raw_cell, row_index, column_index)
            key = (cell.row, cell.column, cell.row_span, cell.column_span)
            previous = cells.get(key)
            if previous is None or (not previous.text and cell.text):
                cells[key] = cell
    return tuple(sorted(cells.values(), key=_cell_sort_key))


def table_from_docling(
    raw_table: Mapping[str, Any],
    *,
    table_id: str,
    page_number: int,
    bbox: BBox | Sequence[float],
    caption: str | None = None,
    caption_id: str | None = None,
    caption_bbox: BBox | Sequence[float] | None = None,
    source_provenance: Sequence[Mapping[str, Any]] = (),
    confidence: float = 0.0,
    crop: TableCropMetadata | None = None,
) -> CanonicalTable:
    """Create a canonical cell grid from a Docling table export dictionary."""

    data = raw_table.get("data")
    raw_grid = data.get("grid") if isinstance(data, Mapping) else raw_table.get("grid")
    if not isinstance(raw_grid, Sequence) or isinstance(raw_grid, (str, bytes)) or not raw_grid:
        raise ValueError("Docling table export does not contain a non-empty data.grid.")
    grid: list[Sequence[Mapping[str, Any]]] = []
    for raw_row in raw_grid:
        if not isinstance(raw_row, Sequence) or isinstance(raw_row, (str, bytes)):
            raise ValueError("Docling table grid rows must be sequences.")
        if not all(isinstance(cell, Mapping) for cell in raw_row):
            raise ValueError("Docling table grid cells must be mappings.")
        grid.append(raw_row)
    cells = cells_from_docling_grid(grid)
    declared_rows = data.get("num_rows") if isinstance(data, Mapping) else None
    declared_columns = data.get("num_cols") if isinstance(data, Mapping) else None
    try:
        row_count = (
            int(declared_rows)
            if declared_rows is not None
            else max(cell.row + cell.row_span for cell in cells)
        )
        column_count = (
            int(declared_columns)
            if declared_columns is not None
            else max(cell.column + cell.column_span for cell in cells)
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("Docling table dimensions are invalid.") from exc
    parsed_bbox = _as_bbox(bbox)
    if parsed_bbox is None:
        raise ValueError("Canonical table requires a non-empty bounding box.")
    parsed_caption_bbox = _as_bbox(caption_bbox) if caption_bbox is not None else None
    warnings: list[str] = []
    try:
        _validate_cells(cells, row_count, column_count)
    except ValueError as exc:
        # Span duplicates have already been collapsed. Remaining overlap means
        # Docling supplied contradictory logical cells and must not be hidden.
        raise ValueError(f"Invalid Docling cell grid for {table_id}: {exc}") from exc
    if not _is_rectangular(cells, row_count, column_count):
        warnings.append("TABLE_HAS_SPANS_OR_GAPS_CSV_NOT_EXPORTED")
    return CanonicalTable(
        table_id=table_id,
        page_number=page_number,
        bbox=parsed_bbox,
        cells=cells,
        row_count=row_count,
        column_count=column_count,
        caption=caption,
        caption_id=caption_id,
        caption_bbox=parsed_caption_bbox,
        source_provenance=tuple(dict(item) for item in source_provenance),
        confidence=confidence,
        structural_warnings=tuple(warnings),
        crop=crop,
    )


def _expanded_matrix(table: CanonicalTable, *, span_fill: str = "") -> list[list[str]]:
    matrix = [["" for _ in range(table.column_count)] for _ in range(table.row_count)]
    for cell in table.cells:
        matrix[cell.row][cell.column] = cell.text
        for row in range(cell.row, cell.row + cell.row_span):
            for column in range(cell.column, cell.column + cell.column_span):
                if row != cell.row or column != cell.column:
                    matrix[row][column] = span_fill
    return matrix


def table_to_markdown(table: CanonicalTable) -> str:
    """Render a deterministic Markdown view; JSON/HTML remain span-authoritative."""

    matrix = _expanded_matrix(table)
    escaped = [[value.replace("|", "\\|").replace("\n", "<br>") for value in row] for row in matrix]
    header = escaped[0]
    lines = ["| " + " | ".join(header) + " |"]
    lines.append("| " + " | ".join("---" for _ in range(table.column_count)) + " |")
    lines.extend("| " + " | ".join(row) + " |" for row in escaped[1:])
    return "\n".join(lines) + "\n"


def table_to_csv(table: CanonicalTable) -> str | None:
    """Return RFC-style CSV only when every logical cell maps to one grid slot."""

    if not table.rectangular:
        return None
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerows(_expanded_matrix(table))
    return output.getvalue()


def table_to_html(table: CanonicalTable) -> str:
    cells_by_origin = {(cell.row, cell.column): cell for cell in table.cells}
    occupied = _HTMLTableParserState()
    lines = [
        f'<table id="{html.escape(table.table_id, quote=True)}" data-page="{table.page_number}">'
    ]
    if table.caption:
        lines.append(f"  <caption>{html.escape(table.caption)}</caption>")
    lines.append("  <tbody>")
    for row in range(table.row_count):
        lines.append("    <tr>")
        for column in range(table.column_count):
            if (row, column) in occupied.occupied:
                continue
            cell = cells_by_origin.get((row, column))
            if cell is None:
                lines.append('      <td data-structural-warning="missing-cell"></td>')
                continue
            tag = "th" if cell.column_header or cell.row_header else "td"
            attributes: list[str] = []
            if cell.row_span > 1:
                attributes.append(f' rowspan="{cell.row_span}"')
            if cell.column_span > 1:
                attributes.append(f' colspan="{cell.column_span}"')
            if cell.column_header:
                attributes.append(' scope="col"')
            elif cell.row_header:
                attributes.append(' scope="row"')
            content = html.escape(cell.text).replace("\n", "<br>")
            lines.append(f"      <{tag}{''.join(attributes)}>{content}</{tag}>")
            for covered_row in range(cell.row, cell.row + cell.row_span):
                for covered_column in range(cell.column, cell.column + cell.column_span):
                    if covered_row != cell.row or covered_column != cell.column:
                        occupied.occupied.add((covered_row, covered_column))
        lines.append("    </tr>")
    lines.extend(("  </tbody>", "</table>"))
    return "\n".join(lines) + "\n"


def export_table_bundle(table: CanonicalTable, output_dir: Path) -> TableExportPaths:
    """Export JSON, Markdown, HTML and, for rectangular grids, CSV."""

    output_dir.mkdir(parents=True, exist_ok=True)
    stem = table.table_id.casefold()
    json_path = output_dir / f"{stem}.json"
    markdown_path = output_dir / f"{stem}.md"
    html_path = output_dir / f"{stem}.html"
    csv_path = output_dir / f"{stem}.csv" if table.rectangular else None
    write_json(json_path, table.as_dict())
    markdown_path.write_text(table_to_markdown(table), encoding="utf-8", newline="\n")
    html_path.write_text(table_to_html(table), encoding="utf-8", newline="\n")
    csv_text = table_to_csv(table)
    if csv_path is not None and csv_text is not None:
        csv_path.write_text(csv_text, encoding="utf-8", newline="")
    return TableExportPaths(
        json_path=json_path,
        markdown_path=markdown_path,
        html_path=html_path,
        csv_path=csv_path,
    )
