from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from jsonschema import Draft202012Validator, FormatChecker  # type: ignore[import-untyped]
from PIL import Image, ImageDraw
from referencing import Registry, Resource
from typer.testing import CliRunner

from legiverted.cli import app
from legiverted.extract.docling_extractor import docling_available
from legiverted.models import ProcessResult
from legiverted.pipeline import process_pdf

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_ROOT = REPOSITORY_ROOT / "schemas" / "v3"


@dataclass(frozen=True)
class AuditRuns:
    source_pdf: Path
    workspace: Path
    results: tuple[ProcessResult, ProcessResult]

    @property
    def output_dirs(self) -> tuple[Path, Path]:
        first, second = self.results
        assert first.output_dir is not None
        assert second.output_dir is not None
        return Path(first.output_dir), Path(second.output_dir)


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return value


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _schemas() -> dict[str, dict[str, Any]]:
    return {path.name: _read_json(path) for path in sorted(SCHEMA_ROOT.glob("*.schema.json"))}


def _schema_registry(schemas: dict[str, dict[str, Any]]) -> Registry:
    return Registry().with_resources(
        (schema["$id"], Resource.from_contents(schema)) for schema in schemas.values()
    )


def _validate_schema(
    schema_name: str,
    instance: dict[str, Any],
    schemas: dict[str, dict[str, Any]],
) -> None:
    Draft202012Validator(
        schemas[schema_name],
        registry=_schema_registry(schemas),
        format_checker=FormatChecker(),
    ).validate(instance)


def _create_mixed_audit_pdf(pdf_path: Path, raster_path: Path) -> None:
    raster = Image.new("RGB", (1400, 800), "white")
    drawing = ImageDraw.Draw(raster)
    drawing.rectangle((15, 15, 1385, 785), outline="black", width=8)
    for index, text in enumerate(
        (
            "RASTERIZED STUDY INSTRUCTIONS",
            "Step 1: inspect the evidence shown in this panel.",
            "Step 2: preserve every physical-page citation.",
            "Step 3: report uncertainty instead of hiding it.",
        )
    ):
        drawing.text((80, 100 + index * 140), text, fill="black")
    raster.save(raster_path)

    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 72), "Synthetic audit document", fontsize=18)
    page.insert_textbox(
        pymupdf.Rect(72, 120, 540, 300),
        "Native page-one evidence remains stable and fully traceable. " * 8,
        fontsize=11,
    )
    page.insert_text((535, 768), "1", fontsize=9)

    page = document.new_page(width=612, height=792)
    page.insert_text((72, 72), "Mixed raster and native evidence", fontsize=18)
    page.insert_image(pymupdf.Rect(60, 125, 552, 500), filename=str(raster_path))
    page.insert_textbox(
        pymupdf.Rect(60, 520, 552, 560),
        "Figure 1. Rasterized instruction panel used only for synthetic validation.",
        fontsize=10,
    )
    page.insert_textbox(
        pymupdf.Rect(60, 590, 552, 680),
        "The native caption and explanatory text must not mask raster-text risk. " * 4,
        fontsize=11,
    )
    page.insert_text((535, 768), "2", fontsize=9)

    page = document.new_page(width=612, height=792)
    page.insert_text((72, 72), "Vector evidence and final observations", fontsize=18)
    shape = page.new_shape()
    for index in range(11):
        x_coordinate = 90 + index * 38
        shape.draw_line(
            pymupdf.Point(x_coordinate, 150),
            pymupdf.Point(x_coordinate, 390),
        )
    for index in range(7):
        y_coordinate = 150 + index * 40
        shape.draw_line(
            pymupdf.Point(90, y_coordinate),
            pymupdf.Point(470, y_coordinate),
        )
    shape.draw_polyline(
        [
            pymupdf.Point(90, 350),
            pymupdf.Point(170, 300),
            pymupdf.Point(250, 320),
            pymupdf.Point(330, 230),
            pymupdf.Point(410, 190),
            pymupdf.Point(470, 170),
        ]
    )
    shape.finish(color=(0.1, 0.2, 0.7), width=2)
    shape.commit()
    page.insert_textbox(
        pymupdf.Rect(90, 405, 500, 440),
        "Figure 2. Deterministic vector trend for registry coverage.",
        fontsize=10,
    )
    page.insert_textbox(
        pymupdf.Rect(72, 480, 540, 650),
        "Final native observations are page bounded and end with punctuation. " * 6,
        fontsize=11,
    )
    page.insert_text((535, 768), "3", fontsize=9)
    document.save(pdf_path)
    document.close()


@pytest.fixture(scope="module")
def audited_runs(tmp_path_factory: pytest.TempPathFactory) -> AuditRuns:
    workspace = tmp_path_factory.mktemp("legiverted-v3-synthetic-audit")
    assert not workspace.resolve().is_relative_to(REPOSITORY_ROOT.resolve())
    source_pdf = workspace / "synthetic-mixed-audit.pdf"
    _create_mixed_audit_pdf(source_pdf, workspace / "raster-panel.png")
    command = [
        "legiverted",
        "process",
        source_pdf.name,
        "--profile",
        "fast",
        "--no-docling",
        "--no-ocr",
        "--no-grobid",
        "--json",
    ]
    results = tuple(
        process_pdf(
            source_pdf.resolve(),
            output_root=(workspace / f"run-{run_number}").resolve(),
            profile="fast",
            command=command,
            disable_docling=True,
            disable_ocr=True,
            disable_grobid=True,
        )
        for run_number in (1, 2)
    )
    return AuditRuns(
        source_pdf=source_pdf,
        workspace=workspace,
        results=(results[0], results[1]),
    )


def test_registry_hashes_counts_and_schema_references_are_valid(
    audited_runs: AuditRuns,
) -> None:
    schemas = _schemas()
    expected_schema_references = {
        "chunks/chunks_page_safe.jsonl": "chunk.schema.json",
        "manifest.json": "manifest.schema.json",
        "processing_report.json": "processing-report.schema.json",
        "qa/qa_report.json": "qa-report.schema.json",
        "qa/quality_assessments.jsonl": "scoped-quality.schema.json",
        "structured/blocks.jsonl": "text-block.schema.json",
        "structured/canonical_figures.jsonl": "canonical-figure.schema.json",
        "structured/canonical_tables.jsonl": "canonical-table.schema.json",
        "structured/notes.jsonl": "note.schema.json",
        "structured/ocr_regions.jsonl": "ocr-region.schema.json",
        "structured/order_diagnostics.jsonl": "order-diagnostic.schema.json",
        "structured/pages.jsonl": "page.schema.json",
        "structured/paragraph_assemblies.jsonl": "paragraph-assembly.schema.json",
        "structured/picture_classifications.jsonl": "picture-classification.schema.json",
        "structured/semantic_blocks.jsonl": "semantic-block.schema.json",
        "structured/semantic_mappings.jsonl": "semantic-mapping.schema.json",
        "structured/vector_visuals.jsonl": "vector-visual.schema.json",
    }

    for result, output_dir in zip(audited_runs.results, audited_runs.output_dirs, strict=True):
        registry = _read_json(output_dir / "artifact_registry.json")
        _validate_schema("artifact-registry.schema.json", registry, schemas)
        _validate_schema(
            "process-result.schema.json",
            result.model_dump(mode="json"),
            schemas,
        )
        records = registry["artifacts"]
        assert isinstance(records, list)
        assert "artifact_registry.json" not in {record["path"] for record in records}
        actual_schema_references = {
            record["path"]: record["schema"]
            for record in records
            if record.get("schema") is not None
        }
        assert actual_schema_references == expected_schema_references

        for record in records:
            relative_path = Path(record["path"])
            assert not relative_path.is_absolute()
            assert ".." not in relative_path.parts
            artifact = output_dir / relative_path
            assert artifact.is_file(), record["path"]
            assert artifact.resolve().is_relative_to(output_dir.resolve())
            assert record["sha256"] == _sha256(artifact)

            if artifact.suffix == ".jsonl":
                instances = _read_jsonl(artifact)
                assert record["record_count"] == len(instances)
            else:
                instances = [_read_json(artifact)] if artifact.suffix == ".json" else []
                assert record["record_count"] is None
            if record.get("schema") is not None:
                for instance in instances:
                    _validate_schema(record["schema"], instance, schemas)

        manifest = _read_json(output_dir / "manifest.json")
        report = _read_json(output_dir / "processing_report.json")
        counts = {
            "chunks/chunks_page_safe.jsonl": manifest["chunk_count"],
            "qa/quality_assessments.jsonl": manifest["quality_assessment_count"],
            "structured/blocks.jsonl": manifest["block_count"],
            "structured/canonical_figures.jsonl": manifest["canonical_figure_count"],
            "structured/canonical_tables.jsonl": manifest["canonical_table_count"],
            "structured/notes.jsonl": manifest["note_count"],
            "structured/order_diagnostics.jsonl": manifest["order_diagnostic_count"],
            "structured/pages.jsonl": manifest["page_count"],
            "structured/paragraph_assemblies.jsonl": manifest["paragraph_assembly_count"],
            "structured/picture_classifications.jsonl": (
                report["counts"]["picture_classification_records"]
            ),
            "structured/semantic_mappings.jsonl": manifest["semantic_mapping_count"],
            "structured/vector_visuals.jsonl": manifest["vector_visual_count"],
        }
        registry_by_path = {record["path"]: record for record in records}
        for path, expected_count in counts.items():
            assert registry_by_path[path]["record_count"] == expected_count

        assert manifest["classified_picture_count"] == 0
        assert manifest["unresolved_picture_classification_count"] == 0
        assert report["counts"]["detected_pictures"] == 0
        assert report["counts"]["classified_pictures"] == 0
        assert report["counts"]["unresolved_picture_classifications"] == 0

        vector_visuals = _read_jsonl(output_dir / "structured/vector_visuals.jsonl")
        assert len(vector_visuals) == 1
        assert set(vector_visuals[0]["bbox"]) == {"x0", "y0", "x1", "y1"}


def test_persistent_artifacts_are_private_by_default(audited_runs: AuditRuns) -> None:
    source_path = str(audited_runs.source_pdf.resolve()).replace("\\", "/").casefold()
    workspace_path = str(audited_runs.workspace.resolve()).replace("\\", "/").casefold()
    home_path = str(Path.home().resolve()).replace("\\", "/").casefold()

    for output_dir in audited_runs.output_dirs:
        manifest = _read_json(output_dir / "manifest.json")
        assert manifest["source_path_at_processing_time"] is None
        assert manifest["output_directory"] == "."
        assert manifest["config"]["record_absolute_paths"] is False
        assert not any(Path(argument).is_absolute() for argument in manifest["command"])

        for artifact in output_dir.rglob("*"):
            if not artifact.is_file() or artifact.suffix.casefold() not in {
                ".csv",
                ".html",
                ".json",
                ".jsonl",
                ".md",
                ".txt",
                ".xml",
                ".yaml",
                ".yml",
            }:
                continue
            persisted = artifact.read_text(encoding="utf-8", errors="replace")
            normalized = persisted.replace("\\", "/").casefold()
            assert source_path not in normalized, artifact
            assert workspace_path not in normalized, artifact
            assert home_path not in normalized, artifact

        qa_report = _read_json(output_dir / "qa/qa_report.json")
        assert "ABSOLUTE_PATH_DISCLOSURE" not in qa_report["issue_codes"]


def test_quality_is_scoped_to_the_raster_page_and_its_chunk(
    audited_runs: AuditRuns,
) -> None:
    result = audited_runs.results[0]
    output_dir = audited_runs.output_dirs[0]
    assert result.exit_code == 0
    assert result.ok is False
    assert result.structurally_valid is True
    assert result.extraction_complete is False
    assert result.semantic_order_reliable is True
    assert result.citation_ready is False
    assert result.warning_count == 1

    report = _read_json(output_dir / "qa/qa_report.json")
    assert report["error_count"] == 0
    assert report["warning_count"] == 1
    assert report["issue_codes"] == ["RASTER_TEXT_RISK"]
    assert report["issues"][0]["page_number"] == 2
    assert report["issues"][0]["scope"] == "page"

    assessments = _read_jsonl(output_dir / "qa/quality_assessments.jsonl")
    by_id = {assessment["assessment_id"]: assessment for assessment in assessments}
    assert by_id["QUALITY-DOCUMENT"]["citation_ready"] is False
    assert by_id["QUALITY-P0001"]["citation_ready"] is True
    assert by_id["QUALITY-P0002"]["citation_ready"] is False
    assert by_id["QUALITY-P0003"]["citation_ready"] is True
    assert by_id["QUALITY-P0002"]["issue_codes"] == ["RASTER_TEXT_RISK"]

    pages = _read_jsonl(output_dir / "structured/pages.jsonl")
    chunks = _read_jsonl(output_dir / "chunks/chunks_page_safe.jsonl")
    assert len(chunks) == 3
    for page in pages:
        assert page["quality"] == by_id[f"QUALITY-P{page['page_number']:04d}"]
    for chunk in chunks:
        assert chunk["quality"] == by_id[f"QUALITY-{chunk['chunk_id']}"]
        if chunk["page_number"] == 2:
            assert chunk["quality"]["extraction_complete"] is False
            assert chunk["quality"]["issue_codes"] == ["RASTER_TEXT_RISK"]
        else:
            assert chunk["quality"]["citation_ready"] is True


def test_inspect_page_and_qa_report_real_scoped_state(audited_runs: AuditRuns) -> None:
    output_dir = audited_runs.output_dirs[0]
    runner = CliRunner()

    page_result = runner.invoke(app, ["inspect-page", str(output_dir), "2", "--json"])
    assert page_result.exit_code == 0, page_result.output
    page_payload = json.loads(page_result.stdout)
    assert page_payload["page_number"] == 2
    assert page_payload["quality"]["extraction_complete"] is False
    assert page_payload["quality"]["citation_ready"] is False
    assert [issue["code"] for issue in page_payload["qa_issues"]] == ["RASTER_TEXT_RISK"]
    assert len(page_payload["ocr_regions"]) == 1
    assert page_payload["ocr_regions"][0]["ocr_attempted"] is False

    vector_result = runner.invoke(app, ["inspect-page", str(output_dir), "3", "--json"])
    assert vector_result.exit_code == 0, vector_result.output
    vector_payload = json.loads(vector_result.stdout)
    assert len(vector_payload["vector_visuals"]) == 1
    assert set(vector_payload["vector_visuals"][0]["bbox"]) == {
        "x0",
        "y0",
        "x1",
        "y1",
    }

    qa_result = runner.invoke(app, ["qa", str(output_dir), "--page", "2", "--json"])
    assert qa_result.exit_code == 0, qa_result.output
    qa_payload = json.loads(qa_result.stdout)
    assert qa_payload["document_ok"] is False
    assert qa_payload["document_quality"]["extraction_complete"] is False
    assert qa_payload["page_quality"]["citation_ready"] is False
    assert qa_payload["issue_count"] == 1
    assert qa_payload["warning_count"] == 1
    assert qa_payload["issues"][0]["code"] == "RASTER_TEXT_RISK"


@pytest.mark.skipif(not docling_available(), reason="Docling optional integration is not installed")
def test_docling_coverage_artifact_is_registered_and_schema_valid(
    audited_runs: AuditRuns,
) -> None:
    config_path = audited_runs.workspace / "academic-without-model-downloads.yaml"
    config_path.write_text(
        "docling:\n  classify_pictures: false\n",
        encoding="utf-8",
        newline="\n",
    )
    result = process_pdf(
        audited_runs.source_pdf.resolve(),
        output_root=(audited_runs.workspace / "run-docling").resolve(),
        profile="academic",
        config_path=config_path,
        command=[
            "legiverted",
            "process",
            audited_runs.source_pdf.name,
            "--profile",
            "academic",
            "--no-ocr",
            "--no-grobid",
            "--json",
        ],
        disable_ocr=True,
        disable_grobid=True,
    )
    assert result.exit_code == 0
    assert result.output_dir is not None
    output_dir = Path(result.output_dir)
    schemas = _schemas()
    registry = _read_json(output_dir / "artifact_registry.json")
    _validate_schema("artifact-registry.schema.json", registry, schemas)
    records = {record["path"]: record for record in registry["artifacts"]}
    coverage_path = "extractors/docling/coverage.json"
    coverage_record = records[coverage_path]
    assert coverage_record["schema"] == "docling-coverage.schema.json"
    assert coverage_record["sha256"] == _sha256(output_dir / coverage_path)
    assert coverage_record["record_count"] is None

    coverage = _read_json(output_dir / coverage_path)
    _validate_schema("docling-coverage.schema.json", coverage, schemas)
    assert coverage["physical_page_count"] == 3
    assert coverage["requested_range"] == [1, 3]
    assert coverage["requested_pages"] == [1, 2, 3]
    assert coverage["pages_seen"] == [1, 2, 3]
    assert coverage["missing_pages"] == []
    assert coverage["coverage_ratio"] == 1.0
    assert coverage["page_coverage_complete"] is True

    for record in registry["artifacts"]:
        if record.get("schema") is None:
            continue
        artifact = output_dir / record["path"]
        instances = _read_jsonl(artifact) if artifact.suffix == ".jsonl" else [_read_json(artifact)]
        for instance in instances:
            _validate_schema(record["schema"], instance, schemas)


def test_repeated_processing_is_deterministic_except_manifest_timestamps(
    audited_runs: AuditRuns,
) -> None:
    first_output, second_output = audited_runs.output_dirs
    first_registry = {
        record["path"]: record
        for record in _read_json(first_output / "artifact_registry.json")["artifacts"]
    }
    second_registry = {
        record["path"]: record
        for record in _read_json(second_output / "artifact_registry.json")["artifacts"]
    }
    assert first_registry.keys() == second_registry.keys()

    changed_hashes = [
        path
        for path in sorted(first_registry)
        if first_registry[path]["sha256"] != second_registry[path]["sha256"]
    ]
    assert changed_hashes == ["manifest.json"]
    for path in first_registry:
        assert first_registry[path]["media_type"] == second_registry[path]["media_type"]
        assert first_registry[path]["schema"] == second_registry[path]["schema"]
        assert first_registry[path]["record_count"] == second_registry[path]["record_count"]

    first_manifest = _read_json(first_output / "manifest.json")
    second_manifest = _read_json(second_output / "manifest.json")
    for volatile_field in ("started_at_utc", "completed_at_utc"):
        first_manifest.pop(volatile_field)
        second_manifest.pop(volatile_field)
    assert first_manifest == second_manifest

    first_issues = _read_json(first_output / "qa/qa_report.json")["issue_ids"]
    second_issues = _read_json(second_output / "qa/qa_report.json")["issue_ids"]
    assert first_issues == second_issues
