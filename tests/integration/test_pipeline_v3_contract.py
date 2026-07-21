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
from legiverted.extract.docling_extractor import DoclingRunResult
from legiverted.models import ToolStatus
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
    classification_path = v3_run.output_dir / "structured" / "picture_classifications.jsonl"
    assert classification_path.is_file()
    assert _read_jsonl(classification_path) == []

    manifest = orjson.loads((v3_run.output_dir / "manifest.json").read_bytes())
    report = orjson.loads((v3_run.output_dir / "processing_report.json").read_bytes())
    assert manifest["classified_picture_count"] == 0
    assert manifest["unresolved_picture_classification_count"] == 0
    assert report["counts"]["detected_pictures"] == 0
    assert report["counts"]["classified_pictures"] == 0
    assert report["counts"]["unresolved_picture_classifications"] == 0

    registry = orjson.loads((v3_run.output_dir / "artifact_registry.json").read_bytes())
    registry_by_path = {record["path"]: record for record in registry["artifacts"]}
    classification_artifact = registry_by_path["structured/picture_classifications.jsonl"]
    assert classification_artifact["schema"] == "picture-classification.schema.json"
    assert classification_artifact["record_count"] == 0
    schema_artifact = registry_by_path["schemas/v3/picture-classification.schema.json"]
    assert schema_artifact["media_type"] == "application/schema+json"
    assert schema_artifact["schema"] is None
    assert schema_artifact["record_count"] is None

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
        "schemas/v3/picture-classification.schema.json",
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


def test_mocked_picture_classification_flows_through_pipeline_without_models(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_pdf = tmp_path / "synthetic-classified-picture.pdf"
    _create_born_digital_pdf(source_pdf, pages=1)
    source_element_id = "#/pictures/0"
    prediction = {
        "classification_label": "diagram",
        "confidence": 0.93,
        "classifier_id": "local-classifier@synthetic-revision",
    }
    docling_document = {
        "pictures": [
            {
                "self_ref": source_element_id,
                "label": "picture",
                "prov": [
                    {
                        "page_no": 1,
                        "bbox": {"l": 100, "t": 592, "r": 400, "b": 392},
                        "coord_origin": "BOTTOMLEFT",
                    }
                ],
                "meta": {
                    "classification": {
                        "predictions": [
                            {
                                "class_name": "diagram",
                                "confidence": 0.93,
                                "created_by": ("local-classifier@synthetic-revision"),
                            }
                        ]
                    }
                },
            }
        ]
    }
    docling_asset = {
        "item_id": "DOCLING-PICTURE-0001",
        "source": "docling_provenance_crop",
        "label": "picture",
        "source_element_id": source_element_id,
        "page_number": 1,
        "bbox": [100.0, 200.0, 400.0, 400.0],
        "caption_text": "Figure 1. Synthetic diagram for contract validation.",
        "caption_bbox": [100.0, 410.0, 400.0, 430.0],
        "picture_classifications": [prediction],
    }

    def fake_docling(*args: object, **kwargs: object) -> DoclingRunResult:
        return DoclingRunResult(
            status=ToolStatus(
                name="docling",
                enabled=True,
                available=True,
                executed=True,
                required=False,
                version="2.113.0",
                detail="Synthetic picture-classification contract fixture.",
            ),
            figures=[docling_asset],
            tables=[],
            coverage={
                "physical_page_count": 1,
                "requested_pages": [1],
                "requested_range": [1, 1],
                "requested_page_count": 1,
                "pages_seen": [1],
                "missing_pages": [],
                "unexpected_pages": [],
                "coverage_ratio": 1.0,
                "page_coverage_complete": True,
                "complete": True,
                "provenance_item_count": 1,
                "conversion_status": "success",
                "version": "2.113.0",
                "configuration": {
                    "enrichment_models": {
                        "picture_classification": {
                            "repo_id": "local-classifier",
                            "revision": "synthetic-revision",
                        }
                    }
                },
                "enrichment_status": {
                    "complete": True,
                    "stages": {
                        "picture_classification": {
                            "requested": True,
                            "status": "success",
                            "detected_count": 1,
                            "completed_count": 1,
                            "unresolved_count": 0,
                            "unresolved_source_element_ids": [],
                        }
                    },
                },
                "enrichments_complete": True,
            },
        )

    monkeypatch.setattr("legiverted.pipeline.run_docling_detailed", fake_docling)
    monkeypatch.setattr(
        "legiverted.pipeline.load_docling_document",
        lambda _path: docling_document,
    )
    config_path = tmp_path / "classification.yaml"
    config_path.write_text(
        "docling:\n  classify_pictures: true\n",
        encoding="utf-8",
        newline="\n",
    )
    result = process_pdf(
        source_pdf,
        output_root=tmp_path / "classified-output",
        profile="standard",
        config_path=config_path,
        disable_ocr=True,
        disable_grobid=True,
        command=["legiverted", "process", source_pdf.name, "--profile", "standard"],
    )

    assert result.exit_code == 0
    assert result.output_dir is not None
    output_dir = Path(result.output_dir)
    records = _read_jsonl(output_dir / "structured" / "picture_classifications.jsonl")
    assert len(records) == 1
    record = records[0]
    assert record["source_element_id"] == source_element_id
    assert record["raw_asset_id"] == "DOCLING-PICTURE-0001"
    assert record["canonical_figure_id"] == "FIG-P0001-001"
    assert record["provenance_resolved"] is True
    assert record["picture_classifications"] == [prediction]
    classification_id = record["classification_id"]

    raw_assets = _read_jsonl(output_dir / "structured" / "visual_assets.jsonl")
    raw_asset = next(item for item in raw_assets if item.get("item_id") == record["raw_asset_id"])
    assert raw_asset["picture_classification_ids"] == [classification_id]
    canonical_figures = _read_jsonl(output_dir / "structured" / "canonical_figures.jsonl")
    canonical_figure = next(
        item
        for item in canonical_figures
        if item.get("canonical_figure_id") == record["canonical_figure_id"]
    )
    assert canonical_figure["picture_classification_ids"] == [classification_id]
    canonical_asset = next(
        item
        for item in canonical_figure["assets"]
        if item.get("asset_id") == record["raw_asset_id"]
    )
    assert canonical_asset["picture_classification_ids"] == [classification_id]

    manifest = orjson.loads((output_dir / "manifest.json").read_bytes())
    report = orjson.loads((output_dir / "processing_report.json").read_bytes())
    assert manifest["classified_picture_count"] == 1
    assert manifest["unresolved_picture_classification_count"] == 0
    assert report["counts"]["classified_pictures"] == 1
    assert report["counts"]["unresolved_picture_classifications"] == 0
    assert report["picture_classification"]["effective"] is True
    assert report["picture_classification"]["classifier_model_id"] == (
        "local-classifier@synthetic-revision"
    )
    assert not Path(manifest["picture_classifications"]).is_absolute()

    registry = orjson.loads((output_dir / "artifact_registry.json").read_bytes())
    registry_by_path = {item["path"]: item for item in registry["artifacts"]}
    artifact = registry_by_path["structured/picture_classifications.jsonl"]
    assert artifact["schema"] == "picture-classification.schema.json"
    assert artifact["record_count"] == 1


def test_disabled_docling_cannot_silently_certify_configured_classification(
    tmp_path: Path,
) -> None:
    source_pdf = tmp_path / "configured-classifier-disabled-docling.pdf"
    _create_born_digital_pdf(source_pdf, pages=1)
    config_path = tmp_path / "classification-required-by-config.yaml"
    config_path.write_text(
        "docling:\n  classify_pictures: true\n",
        encoding="utf-8",
        newline="\n",
    )

    result = process_pdf(
        source_pdf,
        output_root=tmp_path / "disabled-docling-output",
        profile="standard",
        config_path=config_path,
        disable_docling=True,
        disable_ocr=True,
        disable_grobid=True,
        command=["legiverted", "process", source_pdf.name, "--no-docling"],
    )

    assert result.exit_code == 0
    assert result.extraction_complete is False
    assert result.citation_ready is False
    assert result.output_dir is not None
    output_dir = Path(result.output_dir)
    coverage = orjson.loads((output_dir / "extractors" / "docling" / "coverage.json").read_bytes())
    stage = coverage["enrichment_status"]["stages"]["picture_classification"]
    assert stage["status"] == "unavailable"

    report = orjson.loads((output_dir / "processing_report.json").read_bytes())
    classification = report["picture_classification"]
    assert classification["configured"] is True
    assert classification["docling_enabled"] is False
    assert classification["requested"] is False
    assert classification["enabled"] is False
    assert classification["effective"] is False
    assert classification["stage_status"] == "unavailable"

    qa = orjson.loads((output_dir / "qa" / "qa_report.json").read_bytes())
    assert "PICTURE_CLASSIFICATION_UNAVAILABLE" in {issue["code"] for issue in qa["issues"]}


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
