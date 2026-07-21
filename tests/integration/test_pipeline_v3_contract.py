"""End-to-end contract checks for schema and pipeline version 3."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import orjson
import pymupdf
import pytest
from typer.testing import CliRunner

from legiverted.cli import app
from legiverted.pipeline import process_pdf


@dataclass(frozen=True)
class V3Run:
    source_pdf: Path
    output_root: Path
    output_dir: Path
    result: Any


def _create_born_digital_pdf(path: Path, *, pages: int = 2) -> None:
    document = pymupdf.open()
    for page_number in range(1, pages + 1):
        page = document.new_page(width=612, height=792)
        page.insert_text(
            (72, 72),
            f"Synthetic reproducible paper - page {page_number}",
            fontsize=16,
        )
        page.insert_textbox(
            pymupdf.Rect(72, 112, 540, 260),
            (
                f"This is native evidence on physical page {page_number}. "
                "It remains traceable through the reconciled semantic layer. "
            )
            * 4,
            fontsize=11,
        )
        page.insert_textbox(
            pymupdf.Rect(72, 300, 540, 470),
            (
                "A second paragraph gives the chunker another independently "
                "bounded native block with stable geometry. "
            )
            * 4,
            fontsize=11,
        )
        page.insert_text((530, 768), str(page_number), fontsize=9)
    document.save(path)
    document.close()


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [orjson.loads(line) for line in path.read_bytes().splitlines() if line]


@pytest.fixture(scope="module")
def v3_run(tmp_path_factory: pytest.TempPathFactory) -> V3Run:
    # Pytest's managed temporary tree is deliberately outside the checkout. This
    # exercises the supported absolute external-input path without copying the
    # input into the repository.
    external_dir = tmp_path_factory.mktemp("legiverted-external-input")
    repository_root = Path(__file__).resolve().parents[2]
    assert not external_dir.resolve().is_relative_to(repository_root.resolve())

    source_pdf = external_dir / "external synthetic source.pdf"
    output_root = external_dir / "processed"
    _create_born_digital_pdf(source_pdf)
    result = process_pdf(
        source_pdf.resolve(),
        output_root=output_root.resolve(),
        profile="fast",
        command=[
            "legiverted",
            "process",
            str(source_pdf.resolve()),
            "--output-root",
            str(output_root.resolve()),
            "--profile",
            "fast",
            "--no-docling",
        ],
        disable_docling=True,
        disable_grobid=True,
    )
    assert result.exit_code == 0
    assert result.output_dir is not None
    return V3Run(
        source_pdf=source_pdf,
        output_root=output_root,
        output_dir=Path(result.output_dir),
        result=result,
    )


def test_v3_manifest_does_not_persist_absolute_paths(v3_run: V3Run) -> None:
    manifest_path = v3_run.output_dir / "manifest.json"
    manifest = orjson.loads(manifest_path.read_bytes())
    serialized = manifest_path.read_text(encoding="utf-8").replace("\\\\", "/").casefold()

    assert manifest["schema_version"] == "3.0"
    assert manifest["source_path_at_processing_time"] is None
    assert manifest["output_directory"] == "."
    assert manifest["source_file_name"] == v3_run.source_pdf.name
    assert str(v3_run.source_pdf.resolve()).replace("\\", "/").casefold() not in serialized
    assert str(v3_run.output_root.resolve()).replace("\\", "/").casefold() not in serialized
    assert not any(Path(argument).is_absolute() for argument in manifest["command"])


def test_v3_emits_dual_corpora_and_reconciled_jsonl(v3_run: V3Run) -> None:
    expected_files = (
        "corpus/native_exact_page_bounded.txt",
        "corpus/native_exact_page_bounded.md",
        "corpus/semantic_page_bounded.txt",
        "corpus/semantic_page_bounded.md",
        "corpus/agent_corpus_page_bounded.txt",
        "structured/semantic_blocks.jsonl",
        "structured/ocr_regions.jsonl",
        "structured/canonical_figures.jsonl",
        "structured/canonical_tables.jsonl",
        "structured/semantic_mappings.jsonl",
        "structured/order_diagnostics.jsonl",
        "structured/paragraph_assemblies.jsonl",
        "structured/notes.jsonl",
        "qa/quality_assessments.jsonl",
        "artifact_registry.json",
    )
    for relative_path in expected_files:
        assert (v3_run.output_dir / relative_path).is_file(), relative_path

    semantic_blocks = _read_jsonl(v3_run.output_dir / "structured" / "semantic_blocks.jsonl")
    assert semantic_blocks
    # Empty derived collections are still valid, explicit JSONL artifacts.
    _read_jsonl(v3_run.output_dir / "structured" / "ocr_regions.jsonl")
    _read_jsonl(v3_run.output_dir / "structured" / "canonical_figures.jsonl")
    _read_jsonl(v3_run.output_dir / "structured" / "canonical_tables.jsonl")

    exact = (v3_run.output_dir / expected_files[0]).read_text(encoding="utf-8")
    semantic = (v3_run.output_dir / expected_files[2]).read_text(encoding="utf-8")
    assert exact.count("<<<PDF_PAGE_START") == 2
    assert semantic.count("<<<PDF_PAGE_START") == 2
    assert exact.count("<<<PDF_PAGE_END") == 2
    assert semantic.count("<<<PDF_PAGE_END") == 2


def test_v3_semantic_and_chunk_provenance_is_page_safe(v3_run: V3Run) -> None:
    evidence_blocks = {
        row["block_id"]: row
        for row in _read_jsonl(v3_run.output_dir / "structured" / "blocks.jsonl")
    }
    semantic_blocks = {
        row["semantic_block_id"]: row
        for row in _read_jsonl(v3_run.output_dir / "structured" / "semantic_blocks.jsonl")
    }
    chunks = _read_jsonl(v3_run.output_dir / "chunks" / "chunks_page_safe.jsonl")

    native_semantic_blocks = [
        block
        for block in semantic_blocks.values()
        if block["semantic_order_source"] != "ocr_region"
    ]
    assert native_semantic_blocks
    for block in native_semantic_blocks:
        evidence_ids = block["evidence_block_ids"]
        evidence_bboxes = block["evidence_bboxes"]
        assert evidence_ids
        assert len(evidence_ids) == len(evidence_bboxes)
        assert all(evidence_id in evidence_blocks for evidence_id in evidence_ids)
        assert all(
            evidence_blocks[evidence_id]["page_number"] == block["page_number"]
            for evidence_id in evidence_ids
        )
        for evidence_id, semantic_bbox in zip(evidence_ids, evidence_bboxes, strict=True):
            assert semantic_bbox == evidence_blocks[evidence_id]["bbox"]

    assert chunks
    for chunk in chunks:
        page_number = chunk["page_number"]
        assert chunk["semantic_block_ids"]
        referenced_semantic = [
            semantic_blocks[semantic_id] for semantic_id in chunk["semantic_block_ids"]
        ]
        assert all(block["page_number"] == page_number for block in referenced_semantic)
        assert all(
            evidence_blocks[evidence_id]["page_number"] == page_number
            for evidence_id in chunk["block_ids"]
        )
        assert set(chunk["block_ids"]) == set(chunk["block_bboxes"])
        for evidence_id, bbox in chunk["block_bboxes"].items():
            native_bbox = evidence_blocks[evidence_id]["bbox"]
            assert bbox == [
                native_bbox["x0"],
                native_bbox["y0"],
                native_bbox["x1"],
                native_bbox["y1"],
            ]


def test_v3_qa_report_exposes_independent_quality_states(v3_run: V3Run) -> None:
    qa_report = orjson.loads((v3_run.output_dir / "qa" / "qa_report.json").read_bytes())
    manifest = orjson.loads((v3_run.output_dir / "manifest.json").read_bytes())
    state_names = (
        "structurally_valid",
        "extraction_complete",
        "semantic_order_reliable",
        "citation_ready",
    )
    for state_name in state_names:
        assert isinstance(qa_report[state_name], bool)
        assert manifest["quality"][state_name] == qa_report[state_name]
        assert getattr(v3_run.result, state_name) == qa_report[state_name]


def test_cli_processes_relative_pdf_from_outside_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repository_root = Path(__file__).resolve().parents[2]
    assert not tmp_path.resolve().is_relative_to(repository_root.resolve())
    source_pdf = tmp_path / "relative-external.pdf"
    _create_born_digital_pdf(source_pdf, pages=1)
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(
        app,
        [
            "process",
            source_pdf.name,
            "--output-root",
            "relative-output",
            "--profile",
            "fast",
            "--no-docling",
            "--no-ocr",
            "--no-grobid",
            "--json",
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["exit_code"] == 0
    assert payload["page_count"] == 1
    assert Path(payload["manifest"]).is_file()
