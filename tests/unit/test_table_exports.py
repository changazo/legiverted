from __future__ import annotations

import csv
import json
from html.parser import HTMLParser
from io import StringIO

from legiverted.export.tables import (
    CanonicalTable,
    TableCell,
    build_table_crop_metadata,
    export_table_bundle,
    table_to_csv,
    table_to_html,
    table_to_markdown,
)
from legiverted.models import PageRecord
from legiverted.reconcile.tables_layer import build_table_layer


class _CellTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.in_cell = False
        self.cells: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"td", "th"}:
            self.in_cell = True
            self.cells.append("")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"}:
            self.in_cell = False

    def handle_data(self, data: str) -> None:
        if self.in_cell:
            self.cells[-1] += data


def _synthetic_table() -> CanonicalTable:
    return CanonicalTable(
        table_id="TABLE-P0002-001",
        page_number=2,
        bbox=(72, 160, 540, 330),
        caption="Table 1. Synthetic measurements.",
        caption_id="P0002-B0004",
        cells=(
            TableCell(0, 0, "System", column_header=True),
            TableCell(0, 1, "Score", column_header=True),
            TableCell(1, 0, "Alpha"),
            TableCell(1, 1, "0.75"),
            TableCell(2, 0, "Beta"),
            TableCell(2, 1, "0.81"),
        ),
        row_count=3,
        column_count=2,
        source_provenance=({"extractor": "synthetic"},),
        confidence=1.0,
        crop=build_table_crop_metadata(
            page_number=2,
            bbox=(72, 160, 540, 330),
            path="tables/table-p0002-001.png",
            source="page_render_crop",
            dpi=200,
        ),
    )


def test_table_json_markdown_csv_html_round_trip(tmp_path) -> None:
    table = _synthetic_table()
    paths = export_table_bundle(table, tmp_path)

    exported_json = json.loads(paths.json_path.read_text(encoding="utf-8"))
    assert [cell["text"] for cell in exported_json["cells"]] == [
        "System",
        "Score",
        "Alpha",
        "0.75",
        "Beta",
        "0.81",
    ]
    assert exported_json["crop"]["path"] == "tables/table-p0002-001.png"

    markdown = table_to_markdown(table)
    assert markdown == ("| System | Score |\n| --- | --- |\n| Alpha | 0.75 |\n| Beta | 0.81 |\n")
    assert paths.markdown_path.read_text(encoding="utf-8") == markdown

    csv_text = table_to_csv(table)
    assert csv_text is not None
    assert list(csv.reader(StringIO(csv_text))) == [
        ["System", "Score"],
        ["Alpha", "0.75"],
        ["Beta", "0.81"],
    ]
    assert paths.csv_path is not None

    parser = _CellTextParser()
    parser.feed(table_to_html(table))
    assert parser.cells == ["System", "Score", "Alpha", "0.75", "Beta", "0.81"]


def test_spans_are_preserved_in_html_and_disable_lossy_csv() -> None:
    table = CanonicalTable(
        table_id="TABLE-P0001-001",
        page_number=1,
        bbox=(50, 50, 500, 250),
        cells=(
            TableCell(0, 0, "Shared heading", column_span=2, column_header=True),
            TableCell(1, 0, "A"),
            TableCell(1, 1, "B"),
        ),
        row_count=2,
        column_count=2,
    )

    assert table_to_csv(table) is None
    assert 'colspan="2"' in table_to_html(table)


def test_docling_bottomleft_caption_bbox_is_persisted_in_top_left_coordinates(
    tmp_path,
) -> None:
    document = {
        "texts": [
            {
                "self_ref": "#/texts/0",
                "text": "Table 1. Synthetic values.",
                "prov": [
                    {
                        "page_no": 1,
                        "bbox": {
                            "l": 72,
                            "t": 300,
                            "r": 540,
                            "b": 280,
                            "coord_origin": "BOTTOMLEFT",
                        },
                    }
                ],
            }
        ],
        "tables": [
            {
                "self_ref": "#/tables/0",
                "captions": [{"$ref": "#/texts/0"}],
                "prov": [
                    {
                        "page_no": 1,
                        "bbox": {
                            "l": 72,
                            "t": 700,
                            "r": 540,
                            "b": 500,
                            "coord_origin": "BOTTOMLEFT",
                        },
                    }
                ],
                "data": {
                    "num_rows": 1,
                    "num_cols": 1,
                    "grid": [
                        [
                            {
                                "start_row_offset_idx": 0,
                                "start_col_offset_idx": 0,
                                "row_span": 1,
                                "col_span": 1,
                                "text": "42",
                            }
                        ]
                    ],
                },
            }
        ],
    }
    page = PageRecord(
        page_index=0,
        page_number=1,
        width=612,
        height=800,
        raw_text="Table 1. Synthetic values.",
        normalized_text="Table 1. Synthetic values.",
        character_count=26,
    )

    result = build_table_layer(
        document,
        docling_table_assets=[],
        pages=[page],
        ocr_regions=[],
        output_dir=tmp_path / "tables" / "canonical",
        output_root=tmp_path,
    )

    assert result.canonical_tables[0].caption_bbox == (72.0, 500.0, 540.0, 520.0)
    assert result.structured_rows[0]["caption_bbox"] == [72.0, 500.0, 540.0, 520.0]
    exported_path = tmp_path / result.structured_rows[0]["exports"]["json"]
    exported = json.loads(exported_path.read_text(encoding="utf-8"))
    assert exported["caption_bbox"] == [72.0, 500.0, 540.0, 520.0]


def _unlinked_docling_table(caption_text: str, caption_bbox: list[float]) -> dict[str, object]:
    return {
        "texts": [
            {
                "self_ref": "#/texts/0",
                "text": caption_text,
                "prov": [
                    {
                        "page_no": 1,
                        "bbox": {
                            "l": caption_bbox[0],
                            "t": caption_bbox[1],
                            "r": caption_bbox[2],
                            "b": caption_bbox[3],
                            "coord_origin": "TOPLEFT",
                        },
                    }
                ],
            }
        ],
        "tables": [
            {
                "self_ref": "#/tables/0",
                "prov": [
                    {
                        "page_no": 1,
                        "bbox": {
                            "l": 100,
                            "t": 200,
                            "r": 500,
                            "b": 400,
                            "coord_origin": "TOPLEFT",
                        },
                    }
                ],
                "data": {
                    "num_rows": 2,
                    "num_cols": 2,
                    "grid": [
                        [
                            {"start_row_offset_idx": 0, "start_col_offset_idx": 0, "text": "A"},
                            {"start_row_offset_idx": 0, "start_col_offset_idx": 1, "text": "B"},
                        ],
                        [
                            {"start_row_offset_idx": 1, "start_col_offset_idx": 0, "text": "1"},
                            {"start_row_offset_idx": 1, "start_col_offset_idx": 1, "text": "2"},
                        ],
                    ],
                },
            }
        ],
    }


def _synthetic_page() -> PageRecord:
    return PageRecord(
        page_index=0,
        page_number=1,
        width=612,
        height=800,
        raw_text="Synthetic page",
        normalized_text="Synthetic page",
        character_count=14,
    )


def test_unlinked_nearby_figure_caption_prevents_false_canonical_table(tmp_path) -> None:
    document = _unlinked_docling_table(
        "Figure 4. Synthetic diagram containing a small matrix.",
        [90, 410, 510, 435],
    )

    result = build_table_layer(
        document,
        docling_table_assets=[],
        pages=[_synthetic_page()],
        ocr_regions=[],
        output_dir=tmp_path / "tables" / "canonical",
        output_root=tmp_path,
    )

    assert result.canonical_tables == ()
    assert result.structured_rows == ()
    assert result.qa_records == ()


def test_unlinked_table_caption_above_grid_is_spatially_resolved(tmp_path) -> None:
    document = _unlinked_docling_table(
        "Table 4. Synthetic values.",
        [90, 165, 510, 190],
    )

    result = build_table_layer(
        document,
        docling_table_assets=[],
        pages=[_synthetic_page()],
        ocr_regions=[],
        output_dir=tmp_path / "tables" / "canonical",
        output_root=tmp_path,
    )

    assert len(result.canonical_tables) == 1
    table = result.canonical_tables[0]
    assert table.caption == "Table 4. Synthetic values."
    assert table.caption_id == "#/texts/0"
    assert table.caption_bbox == (90.0, 165.0, 510.0, 190.0)
    assert table.confidence == 0.86
    assert table.source_provenance[0]["caption_resolution"] == "spatial_table_caption"


def test_narrative_table_reference_is_not_promoted_to_caption(tmp_path) -> None:
    document = _unlinked_docling_table(
        "Table 4 shows the values discussed in the following analysis.",
        [90, 165, 510, 190],
    )

    result = build_table_layer(
        document,
        docling_table_assets=[],
        pages=[_synthetic_page()],
        ocr_regions=[],
        output_dir=tmp_path / "tables" / "canonical",
        output_root=tmp_path,
    )

    assert len(result.canonical_tables) == 1
    table = result.canonical_tables[0]
    assert table.caption is None
    assert table.caption_id is None
    assert table.confidence == 0.72
    assert "TABLE_CAPTION_ASSOCIATION_RISK" in table.structural_warnings
