from __future__ import annotations

import importlib.metadata
import platform
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from legiverted import __version__
from legiverted.chunk.page_safe import build_page_safe_chunks
from legiverted.config import load_profile
from legiverted.exceptions import ProcessingError, QAError
from legiverted.export.corpus import write_corpora
from legiverted.export.readme import write_output_readme
from legiverted.extract.docling_extractor import run_docling
from legiverted.extract.grobid_extractor import run_grobid
from legiverted.extract.pymupdf_extractor import extract_document, native_character_counts
from legiverted.ingest import copy_source_pdf, prepare_output_dir, validate_pdf
from legiverted.inspect_pdf import inspect_pdf
from legiverted.models import ProcessingManifest, ProcessResult, ToolStatus
from legiverted.ocr import run_ocr, should_run_ocr
from legiverted.qa.overlays import render_overlays
from legiverted.qa.validators import validate_outputs
from legiverted.utils import (
    git_commit,
    relative_posix,
    sha256_file,
    slugify,
    write_json,
    write_jsonl,
)


def _distribution_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _core_tool_statuses() -> list[ToolStatus]:
    return [
        ToolStatus(
            name="pymupdf",
            enabled=True,
            available=True,
            executed=True,
            required=True,
            version=_distribution_version("PyMuPDF"),
            detail="Primary page, block, coordinate, image, and render extractor.",
        ),
        ToolStatus(
            name="pypdf",
            enabled=True,
            available=True,
            executed=True,
            required=True,
            version=_distribution_version("pypdf"),
            detail="PDF metadata and internal page-label extractor.",
        ),
    ]


def process_pdf(
    input_pdf: Path,
    *,
    output_root: Path,
    profile: str = "standard",
    config_path: Path | None = None,
    document_id: str | None = None,
    overwrite: bool = False,
    command: list[str] | None = None,
    disable_ocr: bool = False,
    disable_docling: bool = False,
    disable_grobid: bool = False,
    grobid_url: str | None = None,
) -> ProcessResult:
    started_at = datetime.now(UTC)
    source_input = validate_pdf(input_pdf)
    config = load_profile(profile, config_path)
    if disable_ocr:
        config.ocr.enabled = False
        config.ocr.mode = "never"
    if disable_docling:
        config.docling.enabled = False
    if disable_grobid:
        config.grobid.enabled = False
    if grobid_url:
        config.grobid.url = grobid_url

    preliminary_hash = sha256_file(source_input)
    resolved_document_id = document_id or f"{slugify(source_input.stem)}__{preliminary_hash[:12]}"
    resolved_document_id = slugify(resolved_document_id)
    output_directory = output_root.expanduser().resolve() / resolved_document_id
    paths = prepare_output_dir(output_directory, overwrite=overwrite)
    source_pdf = copy_source_pdf(source_input, paths.source)

    inspection = inspect_pdf(source_pdf)
    write_json(paths.source / "pdf_metadata.json", inspection.model_dump(mode="json"))
    (paths.source / "sha256.txt").write_text(inspection.sha256 + "\n", encoding="utf-8")

    native_counts = native_character_counts(source_pdf)
    run_ocr_decision, ocr_reason = should_run_ocr(native_counts, config.ocr)
    extraction_pdf = source_pdf
    extraction_source = "native"
    tool_statuses = _core_tool_statuses()

    if run_ocr_decision:
        ocr_target = paths.source / "ocr_enriched.pdf"
        ocr_status = run_ocr(source_pdf, ocr_target, config.ocr, required=False)
        tool_statuses.append(ocr_status)
        if ocr_status.executed and ocr_target.exists():
            extraction_pdf = ocr_target
            extraction_source = "ocr_enriched"
    else:
        tool_statuses.append(
            ToolStatus(
                name="ocrmypdf",
                enabled=config.ocr.enabled,
                available=_distribution_version("ocrmypdf") is not None,
                executed=False,
                required=False,
                version=_distribution_version("ocrmypdf"),
                detail=ocr_reason,
            )
        )

    pages, embedded_images = extract_document(
        extraction_pdf,
        pdf_page_labels=inspection.page_labels,
        output_root=paths.root,
        page_images_dir=paths.page_images,
        figures_dir=paths.figures,
        render_pages=config.render_pages,
        render_dpi=config.render_dpi,
        extract_embedded_images=config.extract_embedded_images,
        normalization_config=config.normalization,
        extraction_source=extraction_source,
    )

    primary_corpus, _ = write_corpora(
        resolved_document_id,
        pages,
        paths.corpus,
        paths.pages,
        paths.pages_raw,
        write_page_markdown=config.write_page_markdown,
        write_raw_pages=config.write_raw_pages,
    )
    (paths.corpus / "document_normalized.txt").write_text(
        "\n\f\n".join(page.normalized_text for page in pages),
        encoding="utf-8",
        newline="\n",
    )

    chunks = build_page_safe_chunks(resolved_document_id, pages, config.chunk_max_chars)

    write_jsonl(paths.structured / "pages.jsonl", (page.model_dump(mode="json") for page in pages))
    if config.write_blocks:
        write_jsonl(
            paths.structured / "blocks.jsonl",
            (
                block.model_dump(mode="json")
                for page in pages
                for block in page.blocks
            ),
        )
    write_jsonl(paths.chunks / "chunks_page_safe.jsonl", (chunk.model_dump(mode="json") for chunk in chunks))
    write_jsonl(
        paths.structured / "embedded_images.jsonl",
        (image.model_dump(mode="json") for image in embedded_images),
    )

    docling_status, docling_figures, docling_tables = run_docling(
        extraction_pdf,
        paths.extractors / "docling",
        paths.root,
        paths.figures,
        paths.tables,
        enabled=config.docling.enabled,
        required=config.docling.required,
    )
    tool_statuses.append(docling_status)

    grobid_status, references, footnotes = run_grobid(
        source_pdf,
        paths.extractors / "grobid",
        paths.structured,
        config.grobid,
    )
    tool_statuses.append(grobid_status)

    if not (paths.structured / "references.jsonl").exists():
        write_jsonl(paths.structured / "references.jsonl", [])
    if not (paths.structured / "footnotes.jsonl").exists():
        write_jsonl(paths.structured / "footnotes.jsonl", [])

    combined_figures: list[dict[str, Any]] = [
        {"source": "pymupdf_embedded_image", **image.model_dump(mode="json")}
        for image in embedded_images
    ]
    combined_figures.extend(docling_figures)
    write_jsonl(paths.structured / "figures.jsonl", combined_figures)
    write_jsonl(paths.structured / "tables.jsonl", docling_tables)

    if config.render_pages:
        try:
            render_overlays(extraction_pdf, pages, paths.visual_overlays)
        except Exception as exc:
            tool_statuses.append(
                ToolStatus(
                    name="qa-overlays",
                    enabled=True,
                    available=True,
                    executed=False,
                    required=False,
                    detail=f"Overlay rendering failed without aborting the corpus: {exc}",
                )
            )

    qa_issues = validate_outputs(
        expected_page_count=inspection.page_count,
        pages=pages,
        chunks=chunks,
        primary_corpus=primary_corpus,
        config=config.qa,
    )
    error_count = sum(issue.severity == "error" for issue in qa_issues)
    warning_count = sum(issue.severity == "warning" for issue in qa_issues)
    write_json(
        paths.qa / "qa_report.json",
        {
            "ok": error_count == 0,
            "error_count": error_count,
            "warning_count": warning_count,
            "issues": [issue.model_dump(mode="json") for issue in qa_issues],
        },
    )
    write_jsonl(
        paths.qa / "suspicious_pages.jsonl",
        (
            issue.model_dump(mode="json")
            for issue in qa_issues
            if issue.page_number is not None
        ),
    )

    copied_hash_after = sha256_file(source_pdf)
    if copied_hash_after != inspection.sha256:
        raise ProcessingError("source/original.pdf changed during processing; refusing to finalize output.")

    write_json(
        paths.root / "processing_report.json",
        {
            "document_id": resolved_document_id,
            "profile": config.profile,
            "ocr": {
                "decision": run_ocr_decision,
                "reason": ocr_reason,
                "native_character_counts": native_counts,
                "extraction_source": extraction_source,
            },
            "counts": {
                "pages": len(pages),
                "blocks": sum(len(page.blocks) for page in pages),
                "chunks": len(chunks),
                "embedded_images": len(embedded_images),
                "docling_figures": len(docling_figures),
                "docling_tables": len(docling_tables),
                "references": len(references),
                "footnotes": len(footnotes),
            },
            "tools": [status.model_dump(mode="json") for status in tool_statuses],
        },
    )

    completed_at = datetime.now(UTC)
    repository_root = Path(__file__).resolve().parents[2]
    manifest = ProcessingManifest(
        pipeline_version=__version__,
        document_id=resolved_document_id,
        input_sha256=inspection.sha256,
        source_file_name=inspection.file_name,
        source_path_at_processing_time=str(source_input),
        output_directory=str(paths.root),
        profile=config.profile,
        command=command or list(sys.argv),
        started_at_utc=started_at,
        completed_at_utc=completed_at,
        python_version=platform.python_version(),
        platform=platform.platform(),
        git_commit=git_commit(repository_root),
        config=config.model_dump(mode="json"),
        tools=tool_statuses,
        page_count=len(pages),
        block_count=sum(len(page.blocks) for page in pages),
        chunk_count=len(chunks),
        figure_count=len(combined_figures),
        qa_error_count=error_count,
        qa_warning_count=warning_count,
        primary_corpus=relative_posix(primary_corpus, paths.root),
        source_pdf=relative_posix(source_pdf, paths.root),
    )
    manifest_path = paths.root / "manifest.json"
    write_json(manifest_path, manifest.model_dump(mode="json"))
    write_output_readme(paths.root / "README.md", manifest)

    if error_count and config.qa.fail_on_error:
        raise QAError(f"Output was generated but failed {error_count} mandatory QA invariant(s).")

    return ProcessResult(
        ok=True,
        document_id=resolved_document_id,
        output_dir=str(paths.root),
        manifest=str(manifest_path),
        primary_corpus=str(primary_corpus),
        page_count=len(pages),
        warning_count=warning_count,
        exit_code=0,
    )
