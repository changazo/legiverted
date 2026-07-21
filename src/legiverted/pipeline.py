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
from legiverted.extract.docling_extractor import run_docling_detailed
from legiverted.extract.grobid_extractor import run_grobid
from legiverted.extract.pymupdf_extractor import extract_document, native_character_counts
from legiverted.ingest import copy_source_pdf, prepare_output_dir, validate_pdf
from legiverted.inspect_pdf import inspect_pdf
from legiverted.models import (
    BoundingBox,
    CanonicalFigureRecord,
    DoclingCoverage,
    ProcessingManifest,
    ProcessResult,
    QAIssue,
    SemanticBlockRecord,
    ToolStatus,
)
from legiverted.ocr import run_ocr, should_run_ocr
from legiverted.ocr_regions import detect_and_ocr_raster_regions
from legiverted.qa.overlays import render_overlays
from legiverted.qa.validators import derive_quality_summary, validate_outputs
from legiverted.reconcile.layer import (
    build_semantic_layer,
    load_docling_document,
)
from legiverted.reconcile.tables_layer import build_table_layer
from legiverted.reconcile.visuals import canonicalize_figures
from legiverted.utils import (
    git_commit,
    relative_posix,
    sanitize_invocation,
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
            detail="Immutable native page, block, coordinate, image, and render evidence.",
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


def _figure_captions(semantic_blocks: list[SemanticBlockRecord]) -> list[dict[str, Any]]:
    return [
        {
            "caption_id": block.semantic_block_id,
            "page_number": block.page_number,
            "text": block.text,
            "bbox": block.evidence_bboxes[0].as_list() if block.evidence_bboxes else None,
        }
        for block in semantic_blocks
        if block.role == "caption" and block.text.strip()
    ]


def _figure_qa_records(
    canonical_rows: list[dict[str, Any]],
) -> list[CanonicalFigureRecord]:
    records: list[CanonicalFigureRecord] = []
    for row in canonical_rows:
        bbox = row.get("bbox")
        bboxes = []
        if isinstance(bbox, list) and len(bbox) == 4:
            bboxes.append(
                BoundingBox(x0=bbox[0], y0=bbox[1], x1=bbox[2], y1=bbox[3])
            )
        records.append(
            CanonicalFigureRecord(
                figure_id=str(row["canonical_figure_id"]),
                page_number=int(row["page_number"]),
                figure_number=row.get("figure_number"),
                caption=row.get("caption"),
                asset_ids=[str(value) for value in row.get("asset_ids", [])],
                source_extractors=[
                    str(value) for value in row.get("source_extractors", [])
                ],
                bboxes=bboxes,
                confidence=float(row.get("confidence", 0.0)),
            )
        )
    return records


def _persistent_path_audit_targets(root: Path) -> list[Path]:
    candidates = [
        root / "source" / "pdf_metadata.json",
        root / "processing_report.json",
        root / "extractors" / "docling" / "coverage.json",
        root / "extractors" / "docling" / "document.json",
    ]
    candidates.extend((root / "structured").glob("*.jsonl"))
    return [path for path in candidates if path.exists()]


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
    resolved_document_id = document_id or (
        f"{slugify(source_input.stem)}__{preliminary_hash[:12]}"
    )
    resolved_document_id = slugify(resolved_document_id)
    output_directory = output_root.expanduser().resolve() / resolved_document_id
    paths = prepare_output_dir(output_directory, overwrite=overwrite)
    source_pdf = copy_source_pdf(source_input, paths.source)

    inspection = inspect_pdf(source_pdf)
    inspection_payload = inspection.model_dump(mode="json")
    inspection_payload["file_name"] = source_input.name
    inspection_payload["source_path"] = (
        str(source_input) if config.record_absolute_paths else "source/original.pdf"
    )
    write_json(paths.source / "pdf_metadata.json", inspection_payload)
    (paths.source / "sha256.txt").write_text(
        inspection.sha256 + "\n", encoding="utf-8"
    )

    native_counts = native_character_counts(source_pdf)
    run_ocr_decision, ocr_reason = should_run_ocr(native_counts, config.ocr)
    semantic_input_pdf = source_pdf
    semantic_input_source = "native"
    tool_statuses = _core_tool_statuses()
    if run_ocr_decision:
        ocr_target = paths.source / "ocr_enriched.pdf"
        ocr_status = run_ocr(source_pdf, ocr_target, config.ocr, required=False)
        tool_statuses.append(ocr_status)
        if ocr_status.executed and ocr_target.exists():
            semantic_input_pdf = ocr_target
            semantic_input_source = "ocr_enriched"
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

    # Evidence is always extracted from the immutable original. OCR-derived text
    # is persisted separately and can never replace native page or block text.
    pages, embedded_images = extract_document(
        source_pdf,
        pdf_page_labels=inspection.page_labels,
        output_root=paths.root,
        page_images_dir=paths.page_images,
        figures_dir=paths.figures,
        render_pages=config.render_pages,
        render_dpi=config.render_dpi,
        extract_embedded_images=config.extract_embedded_images,
        normalization_config=config.normalization,
        extraction_source="native",
    )

    docling_result = run_docling_detailed(
        semantic_input_pdf,
        paths.extractors / "docling",
        paths.root,
        paths.figures,
        paths.tables,
        enabled=config.docling.enabled,
        required=config.docling.required,
        source_page_count=inspection.page_count,
    )
    tool_statuses.append(docling_result.status)
    docling_coverage = (
        DoclingCoverage.model_validate(docling_result.coverage)
        if docling_result.coverage is not None
        else None
    )
    docling_document = load_docling_document(
        paths.extractors / "docling" / "document.json"
    )

    ocr_regions = detect_and_ocr_raster_regions(
        source_pdf,
        pages,
        embedded_images,
        paths.ocr_regions,
        paths.root,
        config.ocr,
    )
    semantic_blocks, _reconciled, semantic_report = build_semantic_layer(
        pages,
        docling_document=(
            docling_document
            if config.semantic.enabled and config.semantic.prefer_docling
            else None
        ),
        docling_coverage=docling_coverage,
        ocr_regions=ocr_regions,
        minimum_docling_mapping_ratio=config.semantic.minimum_reliable_confidence,
    )

    table_layer = build_table_layer(
        docling_document,
        docling_table_assets=docling_result.tables,
        pages=pages,
        ocr_regions=ocr_regions,
        output_dir=paths.canonical_tables,
        output_root=paths.root,
    )

    raw_visual_assets: list[dict[str, Any]] = [
        {"source": "pymupdf_embedded_image", **image.model_dump(mode="json")}
        for image in embedded_images
    ]
    raw_visual_assets.extend(docling_result.figures)
    figure_result = canonicalize_figures(
        raw_visual_assets,
        captions=_figure_captions(semantic_blocks),
        page_sizes={page.page_number: (page.width, page.height) for page in pages},
        asset_root=paths.root,
    )
    canonical_figure_rows = list(figure_result.canonical_figures)
    canonical_figure_records = _figure_qa_records(canonical_figure_rows)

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

    primary_corpus, exact_corpus, semantic_corpus = write_corpora(
        resolved_document_id,
        pages,
        paths.corpus,
        paths.pages,
        paths.pages_raw,
        paths.pages_semantic,
        semantic_blocks=semantic_blocks,
        table_anchors_by_page=table_layer.anchors_by_page,
        write_page_markdown=config.write_page_markdown,
        write_raw_pages=config.write_raw_pages,
    )
    (paths.corpus / "document_normalized.txt").write_text(
        "\n\f\n".join(page.semantic_text for page in pages),
        encoding="utf-8",
        newline="\n",
    )
    chunks = build_page_safe_chunks(
        resolved_document_id,
        pages,
        config.chunk_max_chars,
        semantic_blocks=semantic_blocks,
    )

    write_jsonl(
        paths.structured / "pages.jsonl",
        (page.model_dump(mode="json") for page in pages),
    )
    if config.write_blocks:
        write_jsonl(
            paths.structured / "blocks.jsonl",
            (
                block.model_dump(mode="json")
                for page in pages
                for block in page.blocks
            ),
        )
    write_jsonl(
        paths.structured / "semantic_blocks.jsonl",
        (block.model_dump(mode="json") for block in semantic_blocks),
    )
    write_json(paths.structured / "semantic_order.json", semantic_report)
    write_jsonl(
        paths.structured / "ocr_regions.jsonl",
        (region.model_dump(mode="json") for region in ocr_regions),
    )
    write_jsonl(
        paths.chunks / "chunks_page_safe.jsonl",
        (chunk.model_dump(mode="json") for chunk in chunks),
    )
    write_jsonl(
        paths.structured / "embedded_images.jsonl",
        (image.model_dump(mode="json") for image in embedded_images),
    )
    write_jsonl(paths.structured / "visual_assets.jsonl", raw_visual_assets)
    write_jsonl(paths.structured / "figures.jsonl", raw_visual_assets)
    write_jsonl(paths.structured / "canonical_figures.jsonl", canonical_figure_rows)
    write_jsonl(paths.structured / "tables.jsonl", docling_result.tables)
    write_jsonl(
        paths.structured / "canonical_tables.jsonl", table_layer.structured_rows
    )

    if config.render_pages:
        try:
            render_overlays(
                source_pdf,
                pages,
                paths.visual_overlays,
                ocr_regions=ocr_regions,
            )
        except Exception as exc:
            tool_statuses.append(
                ToolStatus(
                    name="qa-overlays",
                    enabled=True,
                    available=True,
                    executed=False,
                    required=False,
                    detail=(
                        "Overlay rendering failed without aborting the corpus: "
                        f"{type(exc).__name__}"
                    ),
                )
            )

    processing_report_path = paths.root / "processing_report.json"
    processing_report: dict[str, Any] = {
        "schema_version": "2.0",
        "document_id": resolved_document_id,
        "profile": config.profile,
        "ocr": {
            "document_level_decision": run_ocr_decision,
            "reason": ocr_reason,
            "native_character_counts": native_counts,
            "semantic_input_source": semantic_input_source,
            "evidence_extraction_source": "native",
            "raster_risk_regions": len(ocr_regions),
            "ocr_regions_generated": sum(
                region.ocr_succeeded and not region.low_confidence
                for region in ocr_regions
            ),
        },
        "docling_coverage": (
            docling_coverage.model_dump(mode="json") if docling_coverage else None
        ),
        "semantic_order": semantic_report,
        "counts": {
            "pages": len(pages),
            "blocks": sum(len(page.blocks) for page in pages),
            "semantic_blocks": len(semantic_blocks),
            "chunks": len(chunks),
            "visual_assets": len(raw_visual_assets),
            "canonical_figures": len(canonical_figure_rows),
            "canonical_tables": len(table_layer.canonical_tables),
            "references": len(references),
            "footnotes": len(footnotes),
        },
        "tools": [status.model_dump(mode="json") for status in tool_statuses],
    }
    write_json(processing_report_path, processing_report)

    qa_issues = validate_outputs(
        expected_page_count=inspection.page_count,
        pages=pages,
        chunks=chunks,
        primary_corpus=primary_corpus,
        config=config.qa,
        semantic_blocks=semantic_blocks,
        docling_coverage=docling_coverage,
        ocr_regions=ocr_regions,
        canonical_figures=canonical_figure_records,
        canonical_tables=list(table_layer.qa_records),
        persisted_artifacts=_persistent_path_audit_targets(paths.root),
        record_absolute_paths=config.record_absolute_paths,
    )
    qa_issues.extend(QAIssue.model_validate(issue) for issue in figure_result.issues)
    qa_issues.sort(
        key=lambda issue: (
            0 if issue.severity == "error" else 1,
            issue.page_number or 0,
            issue.code,
            tuple(issue.related_ids),
        )
    )
    quality = derive_quality_summary(qa_issues)
    error_count = sum(issue.severity == "error" for issue in qa_issues)
    warning_count = sum(issue.severity == "warning" for issue in qa_issues)
    write_json(
        paths.qa / "qa_report.json",
        {
            "schema_version": "2.0",
            "ok": quality.citation_ready,
            **quality.model_dump(mode="json"),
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
    processing_report["quality"] = quality.model_dump(mode="json")
    processing_report["qa"] = {
        "error_count": error_count,
        "warning_count": warning_count,
    }
    write_json(processing_report_path, processing_report)

    copied_hash_after = sha256_file(source_pdf)
    if copied_hash_after != inspection.sha256:
        raise ProcessingError(
            "source/original.pdf changed during processing; refusing to finalize output."
        )

    completed_at = datetime.now(UTC)
    repository_root = Path(__file__).resolve().parents[2]
    manifest = ProcessingManifest(
        pipeline_version=__version__,
        document_id=resolved_document_id,
        input_sha256=inspection.sha256,
        source_file_name=source_input.name,
        source_path_at_processing_time=(
            str(source_input) if config.record_absolute_paths else None
        ),
        output_directory=str(paths.root) if config.record_absolute_paths else ".",
        profile=config.profile,
        command=sanitize_invocation(
            command or list(sys.argv),
            processing_root=paths.root,
            record_absolute_paths=config.record_absolute_paths,
        ),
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
        figure_count=len(canonical_figure_rows),
        visual_asset_count=len(raw_visual_assets),
        canonical_figure_count=len(canonical_figure_rows),
        canonical_table_count=len(table_layer.canonical_tables),
        qa_error_count=error_count,
        qa_warning_count=warning_count,
        primary_corpus=relative_posix(primary_corpus, paths.root),
        exact_corpus=relative_posix(exact_corpus, paths.root),
        semantic_corpus=relative_posix(semantic_corpus, paths.root),
        source_pdf=relative_posix(source_pdf, paths.root),
        docling_coverage=docling_coverage,
        quality=quality,
    )
    manifest_path = paths.root / "manifest.json"
    write_json(manifest_path, manifest.model_dump(mode="json"))
    write_output_readme(paths.root / "README.md", manifest)

    if error_count and config.qa.fail_on_error:
        raise QAError(
            f"Output was generated but failed {error_count} mandatory QA invariant(s)."
        )

    return ProcessResult(
        ok=quality.citation_ready,
        document_id=resolved_document_id,
        output_dir=str(paths.root),
        manifest=str(manifest_path),
        primary_corpus=str(primary_corpus),
        page_count=len(pages),
        warning_count=warning_count,
        structurally_valid=quality.structurally_valid,
        extraction_complete=quality.extraction_complete,
        semantic_order_reliable=quality.semantic_order_reliable,
        citation_ready=quality.citation_ready,
        exit_code=0,
    )
