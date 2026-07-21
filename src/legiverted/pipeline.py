from __future__ import annotations

import importlib.metadata
import json
import platform
import sys
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import Any

import pymupdf

from legiverted import __version__
from legiverted.chunk.page_safe import build_page_safe_chunks
from legiverted.config import load_profile
from legiverted.exceptions import ProcessingError, QAError
from legiverted.export.corpus import write_corpora
from legiverted.export.readme import write_output_readme
from legiverted.extract.docling_extractor import run_docling_detailed
from legiverted.extract.grobid_extractor import run_grobid
from legiverted.extract.pymupdf_extractor import extract_document, native_character_counts
from legiverted.extract.vector_visuals import detect_vector_visual_regions
from legiverted.ingest import copy_source_pdf, prepare_output_dir, validate_pdf
from legiverted.inspect_pdf import inspect_pdf
from legiverted.models import (
    ArtifactRecord,
    ArtifactRegistry,
    BoundingBox,
    CanonicalFigureRecord,
    DoclingCoverage,
    ParagraphAssemblyRecord,
    ProcessingManifest,
    ProcessResult,
    QAIssue,
    SemanticBlockRecord,
    SemanticMappingRecord,
    ToolStatus,
)
from legiverted.models import (
    VectorVisualRecord as VectorVisualArtifactRecord,
)
from legiverted.ocr import run_ocr, should_run_ocr
from legiverted.ocr_regions import detect_and_ocr_raster_regions
from legiverted.qa.overlays import render_overlays
from legiverted.qa.validators import derive_scoped_quality_assessments, validate_outputs
from legiverted.reconcile.continuations import build_cross_page_assemblies
from legiverted.reconcile.diagnostics import build_order_diagnostics
from legiverted.reconcile.layer import (
    build_semantic_layer,
    load_docling_document,
)
from legiverted.reconcile.notes import reconcile_notes
from legiverted.reconcile.picture_classifications import (
    PictureClassificationLayerResult,
    build_picture_classification_layer,
)
from legiverted.reconcile.tables_layer import build_table_layer
from legiverted.reconcile.visual_text import apply_canonical_visual_roles
from legiverted.reconcile.visuals import canonicalize_figures
from legiverted.utils import (
    atomic_write_bytes,
    git_commit,
    relative_posix,
    sanitize_invocation,
    sha256_file,
    slugify,
    write_json,
    write_jsonl,
)

_PICTURE_CLASSIFICATION_SCHEMA = "picture-classification.schema.json"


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
            bboxes.append(BoundingBox(x0=bbox[0], y0=bbox[1], x1=bbox[2], y1=bbox[3]))
        records.append(
            CanonicalFigureRecord(
                figure_id=str(row["canonical_figure_id"]),
                page_number=int(row["page_number"]),
                figure_number=row.get("figure_number"),
                caption=row.get("caption"),
                asset_ids=[str(value) for value in row.get("asset_ids", [])],
                source_extractors=[str(value) for value in row.get("source_extractors", [])],
                bboxes=bboxes,
                panel_count=int(row.get("panel_count", 1)),
                is_multi_panel=bool(row.get("is_multi_panel", False)),
                confidence=float(row.get("confidence", 0.0)),
                warnings=[str(value) for value in row.get("warnings", [])],
            )
        )
    return records


def _persistent_path_audit_targets(root: Path) -> list[Path]:
    suffixes = {".json", ".jsonl", ".md", ".txt", ".yaml", ".yml"}
    return sorted(
        path
        for path in root.rglob("*")
        if path.is_file()
        and path.suffix.casefold() in suffixes
        and "source/original.pdf" not in path.as_posix()
    )


def _mapping_records(report: dict[str, Any]) -> list[SemanticMappingRecord]:
    rows = report.get("mapping_records", [])
    return [SemanticMappingRecord.model_validate(row) for row in rows if isinstance(row, dict)]


def _figure_anchors(
    rows: list[dict[str, Any]],
) -> dict[int, list[str]]:
    anchors: dict[int, list[str]] = {}
    for row in rows:
        page_number = int(row["page_number"])
        figure_id = str(row["canonical_figure_id"])
        caption = str(row.get("caption") or "").replace("\n", " ").strip()
        anchors.setdefault(page_number, []).append(
            f"[[CANONICAL_FIGURE id={figure_id} caption={caption!r}]]"
        )
    return anchors


def _visual_asset_id(row: dict[str, Any], index: int) -> str:
    for key in ("asset_id", "image_id", "item_id", "id"):
        value = row.get(key)
        if value:
            return str(value)
    return f"VISUAL-ASSET-{index:04d}"


def _apply_picture_classification_updates(
    raw_visual_assets: list[dict[str, Any]],
    canonical_figures: list[dict[str, Any]],
    layer: PictureClassificationLayerResult,
) -> None:
    raw_updates = layer.raw_asset_updates
    for index, row in enumerate(raw_visual_assets, start=1):
        update = raw_updates.get(_visual_asset_id(row, index))
        if update is not None:
            row.update(update)
    figure_updates = layer.canonical_figure_updates
    for row in canonical_figures:
        figure_id = str(row.get("canonical_figure_id") or "")
        update = figure_updates.get(figure_id)
        if update is not None:
            row.update(update)
        assets = row.get("assets", [])
        if not isinstance(assets, list):
            continue
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            raw_update = raw_updates.get(str(asset.get("asset_id") or ""))
            if raw_update is not None:
                asset.update(raw_update)


def _registered_artifact_paths(registry_path: Path) -> set[str]:
    payload = json.loads(registry_path.read_text(encoding="utf-8"))
    registry = ArtifactRegistry.model_validate(payload)
    return {record.path for record in registry.artifacts}


def _classifier_model_id(coverage: DoclingCoverage | None) -> str | None:
    if coverage is None:
        return None
    enrichments = coverage.configuration.get("enrichment_models", {})
    if not isinstance(enrichments, dict):
        return None
    metadata = enrichments.get("picture_classification")
    if not isinstance(metadata, dict):
        return None
    repository = str(metadata.get("repo_id") or "").strip()
    revision = str(metadata.get("revision") or "").strip()
    name = str(metadata.get("name") or "").strip()
    if repository and revision:
        return f"{repository}@{revision}"
    return repository or name or None


def _materialize_picture_classification_schema(output_root: Path) -> Path:
    """Copy the additive schema into the portable per-document artifact set."""

    package_schema = files("legiverted").joinpath("schemas", "v3", _PICTURE_CLASSIFICATION_SCHEMA)
    if package_schema.is_file():
        schema_bytes = package_schema.read_bytes()
    else:
        development_schema = (
            Path(__file__).resolve().parents[2] / "schemas" / "v3" / _PICTURE_CLASSIFICATION_SCHEMA
        )
        schema_bytes = development_schema.read_bytes()
    destination = output_root / "schemas" / "v3" / _PICTURE_CLASSIFICATION_SCHEMA
    atomic_write_bytes(destination, schema_bytes)
    return destination


def _vector_visual_records(source_pdf: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with pymupdf.open(source_pdf) as document:
        for index, page in enumerate(document, start=1):
            for record in detect_vector_visual_regions(page, page_number=index):
                records.append(dict(record))
    return records


def _vector_visual_artifact_records(
    records: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Serialize detector-native bboxes through the public artifact model."""

    serialized: list[dict[str, Any]] = []
    for record in records:
        bbox = record["bbox"]
        modeled = VectorVisualArtifactRecord.model_validate(
            {
                **record,
                "bbox": BoundingBox(
                    x0=float(bbox[0]),
                    y0=float(bbox[1]),
                    x1=float(bbox[2]),
                    y1=float(bbox[3]),
                ),
            }
        )
        serialized.append(modeled.model_dump(mode="json"))
    return serialized


_ARTIFACT_SCHEMAS = {
    "manifest.json": "manifest.schema.json",
    "processing_report.json": "processing-report.schema.json",
    "coverage.json": "docling-coverage.schema.json",
    "pages.jsonl": "page.schema.json",
    "blocks.jsonl": "text-block.schema.json",
    "semantic_blocks.jsonl": "semantic-block.schema.json",
    "semantic_mappings.jsonl": "semantic-mapping.schema.json",
    "order_diagnostics.jsonl": "order-diagnostic.schema.json",
    "paragraph_assemblies.jsonl": "paragraph-assembly.schema.json",
    "notes.jsonl": "note.schema.json",
    "ocr_regions.jsonl": "ocr-region.schema.json",
    "vector_visuals.jsonl": "vector-visual.schema.json",
    "canonical_figures.jsonl": "canonical-figure.schema.json",
    "canonical_tables.jsonl": "canonical-table.schema.json",
    "picture_classifications.jsonl": "picture-classification.schema.json",
    "chunks_page_safe.jsonl": "chunk.schema.json",
    "quality_assessments.jsonl": "scoped-quality.schema.json",
    "qa_report.json": "qa-report.schema.json",
}


def _write_artifact_registry(root: Path) -> Path:
    rows: list[ArtifactRecord] = []
    registry_path = root / "artifact_registry.json"
    for path in sorted(candidate for candidate in root.rglob("*") if candidate.is_file()):
        if path == registry_path:
            continue
        suffix = path.suffix.casefold()
        relative_path = relative_posix(path, root)
        media_type = {
            ".json": "application/json",
            ".jsonl": "application/x-ndjson",
            ".pdf": "application/pdf",
            ".png": "image/png",
            ".md": "text/markdown",
            ".txt": "text/plain",
            ".xml": "application/xml",
            ".csv": "text/csv",
            ".html": "text/html",
        }.get(suffix, "application/octet-stream")
        if path.name.endswith(".schema.json"):
            media_type = "application/schema+json"
        record_count = None
        if suffix == ".jsonl":
            record_count = sum(1 for line in path.read_bytes().splitlines() if line.strip())
        rows.append(
            ArtifactRecord(
                path=relative_path,
                media_type=media_type,
                schema=(
                    None
                    if relative_path.startswith("schemas/")
                    else _ARTIFACT_SCHEMAS.get(path.name)
                ),
                record_count=record_count,
                sha256=sha256_file(path),
            )
        )
    registry = ArtifactRegistry(artifacts=rows)
    write_json(registry_path, registry.model_dump(mode="json", by_alias=True))
    return registry_path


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
    resolved_document_id = document_id or (f"{slugify(source_input.stem)}__{preliminary_hash[:12]}")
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
    (paths.source / "sha256.txt").write_text(inspection.sha256 + "\n", encoding="utf-8")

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
    vector_visuals = _vector_visual_records(source_pdf)

    docling_result = run_docling_detailed(
        semantic_input_pdf,
        paths.extractors / "docling",
        paths.root,
        paths.figures,
        paths.tables,
        enabled=config.docling.enabled,
        required=config.docling.required,
        source_page_count=inspection.page_count,
        page_batch_size=config.docling.page_batch_size,
        cache_enabled=config.docling.cache_enabled,
        cache_dir=paths.root.parent / ".legiverted-cache" / "docling",
        classify_pictures=config.docling.classify_pictures,
        picture_images_scale=config.docling.picture_images_scale,
    )
    tool_statuses.append(docling_result.status)
    docling_coverage = (
        DoclingCoverage.model_validate(docling_result.coverage)
        if docling_result.coverage is not None
        else None
    )
    picture_stage_status = "disabled"
    if docling_coverage is not None:
        enrichment_stages = docling_coverage.enrichment_status.get("stages", {})
        if isinstance(enrichment_stages, dict):
            picture_stage = enrichment_stages.get("picture_classification")
            if isinstance(picture_stage, dict):
                picture_stage_status = str(picture_stage.get("status") or "unknown")
    picture_classification_requested = bool(
        config.docling.enabled and config.docling.classify_pictures
    )
    picture_classification_effective = bool(
        picture_classification_requested and picture_stage_status in {"success", "not_applicable"}
    )
    classifier_model_id = _classifier_model_id(docling_coverage)
    docling_document = load_docling_document(paths.extractors / "docling" / "document.json")

    ocr_regions = detect_and_ocr_raster_regions(
        source_pdf,
        pages,
        embedded_images,
        paths.ocr_regions,
        paths.root,
        config.ocr,
        cache_dir=paths.root.parent / ".legiverted-cache" / "ocr",
    )
    semantic_blocks, _reconciled, semantic_report = build_semantic_layer(
        pages,
        docling_document=(
            docling_document if config.semantic.enabled and config.semantic.prefer_docling else None
        ),
        docling_coverage=docling_coverage,
        ocr_regions=ocr_regions,
        minimum_docling_mapping_ratio=config.semantic.minimum_docling_mapping_ratio,
        minimum_block_order_confidence=config.semantic.minimum_block_order_confidence,
        exclude_furniture=config.semantic.exclude_furniture,
    )
    semantic_mappings = _mapping_records(semantic_report)
    order_diagnostics = build_order_diagnostics(
        pages,
        semantic_blocks,
        semantic_mappings,
        semantic_report,
        minimum_page_confidence=config.semantic.minimum_page_order_confidence,
    )
    diagnostics_by_page: dict[int, list[str]] = {}
    for diagnostic in order_diagnostics:
        diagnostics_by_page.setdefault(diagnostic.page_number, []).append(diagnostic.diagnostic_id)
    for page in pages:
        page.order_diagnostic_ids = diagnostics_by_page.get(page.page_number, [])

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
    raw_visual_assets.extend(
        {
            **row,
            "asset_id": row["vector_visual_id"],
            "item_id": row["vector_visual_id"],
            "label": (
                "decorative"
                if row["confidence"] < 0.58
                or ("PAGE_EDGE_PROXIMITY" in row["risk_flags"] and row["page_area_ratio"] < 0.03)
                else "picture"
            ),
        }
        for row in vector_visuals
    )
    figure_result = canonicalize_figures(
        raw_visual_assets,
        captions=_figure_captions(semantic_blocks),
        page_sizes={page.page_number: (page.width, page.height) for page in pages},
        asset_root=paths.root,
    )
    canonical_figure_rows = list(figure_result.canonical_figures)
    picture_classification_layer = build_picture_classification_layer(
        docling_document,
        pages=pages,
        raw_visual_assets=raw_visual_assets,
        canonical_figures=canonical_figure_rows,
        classification_requested=picture_classification_requested,
        classifier_model_id=classifier_model_id,
    )
    _apply_picture_classification_updates(
        raw_visual_assets,
        canonical_figure_rows,
        picture_classification_layer,
    )
    canonical_figure_records = _figure_qa_records(canonical_figure_rows)

    visual_role_counts = apply_canonical_visual_roles(
        pages,
        semantic_blocks,
        canonical_figure_rows,
        table_layer.structured_rows,
        include_figure_text_in_chunks=config.semantic.include_figure_text_in_chunks,
    )
    for semantic in semantic_blocks:
        if semantic.role == "raster_text":
            semantic.excluded_from_chunks = not config.semantic.include_raster_text_in_chunks
    paragraph_assemblies: list[ParagraphAssemblyRecord] = []
    if config.semantic.cross_page_assemblies:
        paragraph_assemblies = build_cross_page_assemblies(
            pages,
            semantic_blocks,
            minimum_confidence=config.semantic.minimum_continuation_confidence,
        )

    grobid_status, references, grobid_notes = run_grobid(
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
    notes = reconcile_notes(grobid_notes, semantic_blocks)
    write_jsonl(
        paths.structured / "notes.jsonl",
        (note.model_dump(mode="json") for note in notes),
    )

    primary_corpus, exact_corpus, semantic_corpus = write_corpora(
        resolved_document_id,
        pages,
        paths.corpus,
        paths.pages,
        paths.pages_raw,
        paths.pages_semantic,
        semantic_blocks=semantic_blocks,
        table_anchors_by_page=table_layer.anchors_by_page,
        figure_anchors_by_page=_figure_anchors(canonical_figure_rows),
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
            (block.model_dump(mode="json") for page in pages for block in page.blocks),
        )
    write_jsonl(
        paths.structured / "semantic_blocks.jsonl",
        (block.model_dump(mode="json") for block in semantic_blocks),
    )
    write_jsonl(
        paths.structured / "semantic_mappings.jsonl",
        (mapping.model_dump(mode="json") for mapping in semantic_mappings),
    )
    write_jsonl(
        paths.structured / "order_diagnostics.jsonl",
        (diagnostic.model_dump(mode="json") for diagnostic in order_diagnostics),
    )
    write_jsonl(
        paths.structured / "paragraph_assemblies.jsonl",
        (assembly.model_dump(mode="json") for assembly in paragraph_assemblies),
    )
    semantic_report["order_diagnostics"] = [
        diagnostic.model_dump(mode="json") for diagnostic in order_diagnostics
    ]
    semantic_report["paragraph_assembly_count"] = len(paragraph_assemblies)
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
    write_jsonl(
        paths.structured / "vector_visuals.jsonl",
        _vector_visual_artifact_records(vector_visuals),
    )
    write_jsonl(paths.structured / "figures.jsonl", raw_visual_assets)
    write_jsonl(paths.structured / "canonical_figures.jsonl", canonical_figure_rows)
    write_jsonl(
        paths.structured / "picture_classifications.jsonl",
        picture_classification_layer.rows,
    )
    _materialize_picture_classification_schema(paths.root)
    write_jsonl(paths.structured / "tables.jsonl", docling_result.tables)
    write_jsonl(paths.structured / "canonical_tables.jsonl", table_layer.structured_rows)

    if config.render_pages:
        try:
            render_overlays(
                source_pdf,
                pages,
                paths.visual_overlays,
                ocr_regions=ocr_regions,
                semantic_blocks=semantic_blocks,
                order_diagnostics=order_diagnostics,
                vector_visuals=vector_visuals,
                canonical_figures=canonical_figure_rows,
                canonical_tables=table_layer.structured_rows,
                picture_classifications=picture_classification_layer.rows,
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
        "schema_version": "3.0",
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
                region.ocr_succeeded and not region.low_confidence for region in ocr_regions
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
            "vector_visuals": len(vector_visuals),
            "canonical_figures": len(canonical_figure_rows),
            "canonical_tables": len(table_layer.canonical_tables),
            **picture_classification_layer.counts,
            "semantic_mappings": len(semantic_mappings),
            "order_diagnostics": len(order_diagnostics),
            "paragraph_assemblies": len(paragraph_assemblies),
            "notes": len(notes),
            "references": len(references),
            "footnotes": sum(note.note_class == "scholarly_footnote" for note in notes),
        },
        "visual_role_counts": visual_role_counts,
        "picture_classification": {
            "configured": config.docling.classify_pictures,
            "docling_enabled": config.docling.enabled,
            "requested": picture_classification_requested,
            "enabled": picture_classification_requested,
            "effective": picture_classification_effective,
            "stage_status": picture_stage_status,
            "classifier_model_id": classifier_model_id,
            "picture_images_scale": config.docling.picture_images_scale,
            "generate_picture_images": False,
            **picture_classification_layer.counts,
        },
        "tools": [status.model_dump(mode="json") for status in tool_statuses],
    }
    write_json(processing_report_path, processing_report)

    preliminary_registry_path = _write_artifact_registry(paths.root)
    registered_artifact_paths = _registered_artifact_paths(preliminary_registry_path)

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
        semantic_mappings=semantic_mappings,
        order_diagnostics=order_diagnostics,
        picture_classifications=list(picture_classification_layer.records),
        picture_classification_issues=list(picture_classification_layer.issues),
        registered_artifact_paths=registered_artifact_paths,
        expected_enrichment_artifacts={
            "structured/picture_classifications.jsonl",
            "schemas/v3/picture-classification.schema.json",
        },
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
    quality, quality_assessments = derive_scoped_quality_assessments(qa_issues, pages, chunks)
    error_count = sum(issue.severity == "error" for issue in qa_issues)
    warning_count = sum(issue.severity == "warning" for issue in qa_issues)
    write_json(
        paths.qa / "qa_report.json",
        {
            "schema_version": "3.0",
            "ok": quality.citation_ready,
            **quality.model_dump(mode="json"),
            "error_count": error_count,
            "warning_count": warning_count,
            "issues": [issue.model_dump(mode="json") for issue in qa_issues],
            "quality_assessments": [
                assessment.model_dump(mode="json") for assessment in quality_assessments
            ],
        },
    )
    write_jsonl(
        paths.qa / "quality_assessments.jsonl",
        (assessment.model_dump(mode="json") for assessment in quality_assessments),
    )
    write_jsonl(
        paths.qa / "suspicious_pages.jsonl",
        (issue.model_dump(mode="json") for issue in qa_issues if issue.page_number is not None),
    )
    processing_report["quality"] = quality.model_dump(mode="json")
    processing_report["qa"] = {
        "error_count": error_count,
        "warning_count": warning_count,
    }
    processing_report["quality_assessment_count"] = len(quality_assessments)
    write_json(processing_report_path, processing_report)
    # Quality is derived after corpus/provenance QA, so persist the now-scoped
    # page and chunk records once more as the final contract artifacts.
    write_jsonl(
        paths.structured / "pages.jsonl",
        (page.model_dump(mode="json") for page in pages),
    )
    write_jsonl(
        paths.chunks / "chunks_page_safe.jsonl",
        (chunk.model_dump(mode="json") for chunk in chunks),
    )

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
        vector_visual_count=len(vector_visuals),
        canonical_figure_count=len(canonical_figure_rows),
        canonical_table_count=len(table_layer.canonical_tables),
        classified_picture_count=picture_classification_layer.classified_picture_count,
        unresolved_picture_classification_count=(
            picture_classification_layer.unresolved_picture_classification_count
        ),
        semantic_mapping_count=len(semantic_mappings),
        order_diagnostic_count=len(order_diagnostics),
        paragraph_assembly_count=len(paragraph_assemblies),
        note_count=len(notes),
        quality_assessment_count=len(quality_assessments),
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
    _write_artifact_registry(paths.root)

    if error_count and config.qa.fail_on_error:
        raise QAError(f"Output was generated but failed {error_count} mandatory QA invariant(s).")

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
