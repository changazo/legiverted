from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from legiverted.cli import app

runner = CliRunner()


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _write_jsonl(path: Path, values: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(value) + "\n" for value in values), encoding="utf-8")


def _quality(*, ready: bool) -> dict[str, bool]:
    return {
        "structurally_valid": True,
        "extraction_complete": ready,
        "semantic_order_reliable": True,
        "citation_ready": ready,
    }


def _make_output(root: Path, *, schema_version: str = "2.0") -> Path:
    document_quality = _quality(ready=False)
    manifest = {
        "schema_version": schema_version,
        "document_id": "diagnostic-fixture",
        "page_count": 2,
        "quality": document_quality,
    }
    _write_json(root / "manifest.json", manifest)

    first_page: dict[str, Any] = {
        "page_number": 1,
        "width": 600,
        "height": 800,
        "pdf_page_label": "i",
        "semantic_order_source": "docling",
        "blocks": [
            {
                "block_id": "P0001-B0001",
                "page_number": 1,
                "text": "Evidence text",
                "bbox": {"x0": 50, "y0": 100, "x1": 550, "y1": 140},
            }
        ],
    }
    if schema_version == "3.0":
        first_page["quality"] = _quality(ready=True)
    _write_jsonl(
        root / "structured" / "pages.jsonl",
        [first_page, {"page_number": 2, "width": 600, "height": 800, "blocks": []}],
    )
    _write_jsonl(
        root / "structured" / "semantic_blocks.jsonl",
        [
            {
                "semantic_block_id": "P0001-S0001",
                "page_number": 1,
                "semantic_order_index": 0,
                "evidence_block_ids": ["P0001-B0001"],
                "text": "Evidence text",
            },
            {
                "semantic_block_id": "P0002-S0001",
                "page_number": 2,
                "semantic_order_index": 0,
                "text": "Other page",
            },
        ],
    )
    _write_json(
        root / "structured" / "semantic_order.json",
        {
            "pages": [
                {
                    "page_number": 1,
                    "semantic_order_source": "docling",
                    "metrics": {"docling_mapping_ratio": 1.0},
                },
                {"page_number": 2, "semantic_order_source": "geometric_fallback"},
            ]
        },
    )
    _write_jsonl(
        root / "chunks" / "chunks_page_safe.jsonl",
        [
            {"chunk_id": "P0001-C0001", "page_number": 1, "text": "Evidence text"},
            {"chunk_id": "P0002-C0001", "page_number": 2, "text": "Other page"},
        ],
    )
    _write_jsonl(
        root / "structured" / "ocr_regions.jsonl",
        [{"region_id": "P0001-OCRR0001", "page_number": 1, "text": "Raster text"}],
    )
    _write_jsonl(
        root / "structured" / "canonical_figures.jsonl",
        [{"figure_id": "FIG-P0001-001", "page_number": 1}],
    )
    _write_jsonl(
        root / "structured" / "canonical_tables.jsonl",
        [{"table_id": "TABLE-P0001-001", "page_number": 1}],
    )
    note_path = (
        root / "structured" / ("notes.jsonl" if schema_version == "3.0" else "footnotes.jsonl")
    )
    note: dict[str, Any] = {"note_id": "NOTE-1", "text": "A note"}
    if schema_version == "3.0":
        note["page_number"] = None
        note["anchor_semantic_block_id"] = "P0001-S0001"
    else:
        note["page_number"] = 1
    _write_jsonl(note_path, [note])
    if schema_version == "3.0":
        _write_jsonl(
            root / "structured" / "picture_classifications.jsonl",
            [
                {"classification_id": "PICCLS-P0001-0001", "page_number": 1},
                {"classification_id": "PICCLS-P0002-0001", "page_number": 2},
            ],
        )
        _write_jsonl(
            root / "structured" / "semantic_mappings.jsonl",
            [{"mapping_id": "P0001-MAP0001", "page_number": 1, "status": "matched"}],
        )
        _write_jsonl(
            root / "structured" / "order_diagnostics.jsonl",
            [{"diagnostic_id": "OD-000001", "page_number": 1, "code": "ORDER_OK"}],
        )
        _write_jsonl(
            root / "structured" / "paragraph_assemblies.jsonl",
            [{"paragraph_id": "PAR-1", "page_numbers": [1, 2], "segments": []}],
        )
        _write_jsonl(
            root / "structured" / "vector_visuals.jsonl",
            [{"vector_visual_id": "VV-P0001-001", "page_number": 1}],
        )
        _write_jsonl(
            root / "qa" / "quality_assessments.jsonl",
            [
                {
                    "assessment_id": "QUALITY-P0001",
                    "scope": "page",
                    "page_number": 1,
                    **_quality(ready=True),
                }
            ],
        )

    issues = [
        {
            "severity": "warning",
            "code": "RASTER_TEXT_RISK",
            "page_number": 1,
            "message": "Inspect raster evidence.",
        },
        {
            "severity": "error",
            "code": "PAGE_COUNT_MISMATCH",
            "page_number": 2,
            "message": "Synthetic second-page issue.",
        },
        {
            "severity": "warning",
            "code": "DOCUMENT_LEVEL_WARNING",
            "page_number": None,
            "message": "Synthetic global issue.",
        },
    ]
    qa_report: dict[str, Any] = {
        "schema_version": schema_version,
        "ok": False,
        "status": "degraded",
        "error_count": 1,
        "warning_count": 2,
        "issues": issues,
    }
    if schema_version == "3.0":
        qa_report["quality"] = document_quality
    else:
        qa_report.update(document_quality)
    _write_json(root / "qa" / "qa_report.json", qa_report)
    return root


def _snapshot(root: Path) -> dict[str, tuple[str, int]]:
    return {
        path.relative_to(root).as_posix(): (
            hashlib.sha256(path.read_bytes()).hexdigest(),
            path.stat().st_mtime_ns,
        )
        for path in root.rglob("*")
        if path.is_file()
    }


@pytest.mark.parametrize("schema_version", ["2.0", "3.0"])
def test_inspect_page_json_reads_all_page_scoped_artifacts_without_writing(
    tmp_path: Path, schema_version: str
) -> None:
    output = _make_output(tmp_path / "output", schema_version=schema_version)
    before = _snapshot(output)

    result = runner.invoke(app, ["inspect-page", str(output), "1", "--json"])

    assert result.exit_code == 0, result.output
    assert len(result.stdout.splitlines()) == 1
    payload = json.loads(result.stdout)
    assert payload["ok"] is True
    assert payload["exit_code"] == 0
    assert payload["schema_version"] == schema_version
    assert payload["page_number"] == 1
    assert payload["page"]["pdf_page_label"] == "i"
    assert payload["page"].get("blocks") is None
    assert [row["block_id"] for row in payload["evidence_blocks"]] == ["P0001-B0001"]
    assert [row["semantic_block_id"] for row in payload["semantic_blocks"]] == ["P0001-S0001"]
    assert payload["semantic_diagnostics"]["metrics"]["docling_mapping_ratio"] == 1.0
    assert [row["chunk_id"] for row in payload["chunks"]] == ["P0001-C0001"]
    assert [row["region_id"] for row in payload["ocr_regions"]] == ["P0001-OCRR0001"]
    assert [row["figure_id"] for row in payload["figures"]] == ["FIG-P0001-001"]
    assert [row["table_id"] for row in payload["tables"]] == ["TABLE-P0001-001"]
    assert [row["note_id"] for row in payload["notes"]] == ["NOTE-1"]
    assert [row["code"] for row in payload["qa_issues"]] == ["RASTER_TEXT_RISK"]
    assert payload["quality"] == (_quality(ready=True) if schema_version == "3.0" else None)
    if schema_version == "3.0":
        assert payload["semantic_mappings"][0]["mapping_id"] == "P0001-MAP0001"
        assert payload["order_diagnostics"][0]["diagnostic_id"] == "OD-000001"
        assert payload["paragraph_assemblies"][0]["page_numbers"] == [1, 2]
        assert payload["vector_visuals"][0]["vector_visual_id"] == "VV-P0001-001"
        assert [row["classification_id"] for row in payload["picture_classifications"]] == [
            "PICCLS-P0001-0001"
        ]
    else:
        assert payload["semantic_mappings"] == []
        assert payload["order_diagnostics"] == []
        assert payload["paragraph_assemblies"] == []
        assert payload["vector_visuals"] == []
        assert payload["picture_classifications"] == []
    assert _snapshot(output) == before


def test_qa_json_reports_document_quality_and_filters_to_a_physical_page(
    tmp_path: Path,
) -> None:
    output = _make_output(tmp_path / "output", schema_version="3.0")
    before = _snapshot(output)

    all_result = runner.invoke(app, ["qa", str(output), "--json"])
    page_result = runner.invoke(app, ["qa", str(output), "--json", "--page", "1"])

    assert all_result.exit_code == 0, all_result.output
    all_payload = json.loads(all_result.stdout)
    assert all_payload["document_ok"] is False
    assert all_payload["document_quality"] == _quality(ready=False)
    assert all_payload["issue_count"] == 3
    assert all_payload["error_count"] == 1
    assert all_payload["warning_count"] == 2

    assert page_result.exit_code == 0, page_result.output
    assert len(page_result.stdout.splitlines()) == 1
    page_payload = json.loads(page_result.stdout)
    assert page_payload["page_number"] == 1
    assert page_payload["page_quality"] == _quality(ready=True)
    assert page_payload["issue_count"] == 1
    assert page_payload["error_count"] == 0
    assert page_payload["warning_count"] == 1
    assert page_payload["issues"][0]["code"] == "RASTER_TEXT_RISK"
    assert _snapshot(output) == before


@pytest.mark.parametrize(
    ("arguments", "expected_error"),
    [
        (["inspect-page", "{output}", "0", "--json"], "outside the available range"),
        (["inspect-page", "{output}", "3", "--json"], "outside the available range"),
        (["qa", "{output}", "--json", "--page", "-1"], "outside the available range"),
    ],
)
def test_diagnostic_page_range_errors_use_stable_input_exit_code(
    tmp_path: Path, arguments: list[str], expected_error: str
) -> None:
    output = _make_output(tmp_path / "output")
    resolved = [value.format(output=output) for value in arguments]

    result = runner.invoke(app, resolved)

    assert result.exit_code == 2
    assert len(result.stdout.splitlines()) == 1
    payload = json.loads(result.stdout)
    assert payload["ok"] is False
    assert payload["exit_code"] == 2
    assert expected_error in payload["error"]


def test_diagnostic_rejects_missing_and_unsupported_outputs_as_input_errors(
    tmp_path: Path,
) -> None:
    missing = runner.invoke(app, ["inspect-page", str(tmp_path / "missing"), "1", "--json"])
    unsupported_dir = tmp_path / "unsupported"
    _write_json(
        unsupported_dir / "manifest.json",
        {"schema_version": "9.0", "document_id": "fixture", "page_count": 1},
    )
    unsupported = runner.invoke(app, ["qa", str(unsupported_dir), "--json"])

    for result in (missing, unsupported):
        assert result.exit_code == 2
        payload = json.loads(result.stdout)
        assert payload["ok"] is False
        assert payload["exit_code"] == 2


def test_malformed_diagnostic_artifact_uses_stable_processing_exit_code(
    tmp_path: Path,
) -> None:
    output = _make_output(tmp_path / "output")
    (output / "structured" / "pages.jsonl").write_text("{not-json}\n", encoding="utf-8")

    result = runner.invoke(app, ["inspect-page", str(output), "1", "--json"])

    assert result.exit_code == 4
    assert len(result.stdout.splitlines()) == 1
    payload = json.loads(result.stdout)
    assert payload["ok"] is False
    assert payload["exit_code"] == 4
    assert "Cannot read JSONL artifact" in payload["error"]
