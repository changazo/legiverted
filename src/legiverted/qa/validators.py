from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from legiverted.models import (
    CanonicalFigureRecord,
    CanonicalTableRecord,
    ChunkRecord,
    DoclingCoverage,
    OCRRegionRecord,
    OrderDiagnosticRecord,
    PageRecord,
    PictureClassificationRecord,
    QAConfig,
    QAIssue,
    QualitySummary,
    ScopedQualityAssessment,
    SemanticBlockRecord,
    SemanticMappingRecord,
)

_ABSOLUTE_PATH = re.compile(r"(?<![A-Za-z])(?:[A-Za-z]:(?:/{1,2}|\\{2})|/(?:Users|home)/)[^\"'\s]+")


def validate_outputs(
    *,
    expected_page_count: int,
    pages: list[PageRecord],
    chunks: list[ChunkRecord],
    primary_corpus: Path,
    config: QAConfig,
    semantic_blocks: list[SemanticBlockRecord] | None = None,
    docling_coverage: DoclingCoverage | None = None,
    ocr_regions: list[OCRRegionRecord] | None = None,
    canonical_figures: list[CanonicalFigureRecord] | None = None,
    canonical_tables: list[CanonicalTableRecord] | None = None,
    semantic_mappings: list[SemanticMappingRecord] | None = None,
    order_diagnostics: list[OrderDiagnosticRecord] | None = None,
    picture_classifications: list[PictureClassificationRecord] | None = None,
    picture_classification_issues: list[QAIssue] | None = None,
    registered_artifact_paths: set[str] | None = None,
    expected_enrichment_artifacts: set[str] | None = None,
    persisted_artifacts: list[Path] | None = None,
    record_absolute_paths: bool = False,
) -> list[QAIssue]:
    issues: list[QAIssue] = list(picture_classification_issues or [])
    picture_classifications = picture_classifications or []

    if len(pages) != expected_page_count:
        issues.append(
            QAIssue(
                severity="error",
                code="PAGE_COUNT_MISMATCH",
                message=f"Expected {expected_page_count} pages but extracted {len(pages)}.",
            )
        )

    page_numbers = [page.page_number for page in pages]
    expected_numbers = list(range(1, expected_page_count + 1))
    if page_numbers != expected_numbers:
        issues.append(
            QAIssue(
                severity="error",
                code="NONCONTIGUOUS_PAGE_NUMBERS",
                message="Physical page numbers are not contiguous and one-based.",
                context={"page_numbers": page_numbers},
            )
        )

    for page in pages:
        if not page.normalized_text.strip() and config.warn_on_empty_page:
            issues.append(
                QAIssue(
                    severity="warning",
                    code="EMPTY_PAGE_TEXT",
                    message="No text was extracted from this page.",
                    page_number=page.page_number,
                )
            )
        replacement_count = page.raw_text.count("�")
        if replacement_count > config.replacement_character_threshold:
            issues.append(
                QAIssue(
                    severity="warning",
                    code="MANY_REPLACEMENT_CHARACTERS",
                    message=f"Page contains {replacement_count} Unicode replacement characters.",
                    page_number=page.page_number,
                )
            )
        for block in page.blocks:
            if not (
                0 <= block.bbox.x0 <= block.bbox.x1 <= page.width + 1
                and 0 <= block.bbox.y0 <= block.bbox.y1 <= page.height + 1
            ):
                issues.append(
                    QAIssue(
                        severity="warning",
                        code="BLOCK_OUTSIDE_PAGE",
                        message=f"Block {block.block_id} has coordinates outside the page bounds.",
                        page_number=page.page_number,
                        context={"bbox": block.bbox.as_list()},
                    )
                )

    valid_pages = set(page_numbers)
    for chunk in chunks:
        if chunk.page_number not in valid_pages:
            issues.append(
                QAIssue(
                    severity="error",
                    code="CHUNK_UNKNOWN_PAGE",
                    message=f"Chunk {chunk.chunk_id} references missing page {chunk.page_number}.",
                )
            )
        block_page_prefix = f"P{chunk.page_number:04d}-"
        foreign = [block for block in chunk.block_ids if not block.startswith(block_page_prefix)]
        if foreign:
            issues.append(
                QAIssue(
                    severity="error",
                    code="CHUNK_CROSSES_PAGE",
                    message=f"Chunk {chunk.chunk_id} references blocks from another page.",
                    page_number=chunk.page_number,
                    context={"foreign_block_ids": foreign},
                )
            )

    if not primary_corpus.exists():
        issues.append(
            QAIssue(
                severity="error",
                code="MISSING_PRIMARY_CORPUS",
                message="Primary page-bounded corpus was not written.",
            )
        )
    else:
        corpus_text = primary_corpus.read_text(encoding="utf-8")
        start_count = corpus_text.count("<<<PDF_PAGE_START")
        end_count = corpus_text.count("<<<PDF_PAGE_END")
        if start_count != expected_page_count or end_count != expected_page_count:
            issues.append(
                QAIssue(
                    severity="error",
                    code="PAGE_MARKER_COUNT_MISMATCH",
                    message=(
                        f"Corpus contains {start_count} start markers and {end_count} end markers "
                        f"for {expected_page_count} pages."
                    ),
                )
            )

    raw_text_counter = Counter(page.raw_text.strip() for page in pages if page.raw_text.strip())
    duplicates = [
        text for text, count in raw_text_counter.items() if count >= 3 and len(text) > 100
    ]
    if duplicates:
        issues.append(
            QAIssue(
                severity="warning",
                code="REPEATED_PAGE_TEXT",
                message="At least three pages have identical long text; extraction may have duplicated content.",
                context={"duplicate_groups": len(duplicates)},
            )
        )

    semantic_blocks = semantic_blocks or []
    docling_coverage = docling_coverage or None
    ocr_regions = ocr_regions or []
    canonical_figures = canonical_figures or []
    canonical_tables = canonical_tables or []
    semantic_mappings = semantic_mappings or []
    order_diagnostics = order_diagnostics or []

    if docling_coverage is not None and not docling_coverage.complete:
        issues.append(
            QAIssue(
                severity="warning",
                code="DOCLING_PAGE_COVERAGE_MISMATCH",
                message="Docling did not represent every requested physical page.",
                related_ids=[f"P{page:04d}" for page in docling_coverage.missing_pages],
                evidence={
                    "requested_pages": docling_coverage.requested_pages,
                    "pages_seen": docling_coverage.pages_seen,
                    "missing_pages": docling_coverage.missing_pages,
                    "coverage_ratio": docling_coverage.coverage_ratio,
                },
                suggested_remediation="Use deterministic geometric fallback and inspect missing pages visually.",
            )
        )

    if docling_coverage is not None:
        stages = docling_coverage.enrichment_status.get("stages", {})
        picture_stage = stages.get("picture_classification") if isinstance(stages, dict) else None
        if isinstance(picture_stage, dict) and picture_stage.get("requested") is True:
            stage_status = str(picture_stage.get("status") or "unknown")
            issue_code = (
                "PICTURE_CLASSIFICATION_UNAVAILABLE"
                if stage_status == "unavailable"
                else "PICTURE_CLASSIFICATION_FAILED"
                if stage_status not in {"success", "not_applicable"}
                else None
            )
            if issue_code and not any(issue.code == issue_code for issue in issues):
                issues.append(
                    QAIssue(
                        severity="warning",
                        code=issue_code,
                        dimension="completeness",
                        message=(
                            "Requested local Docling picture classification was unavailable."
                            if issue_code == "PICTURE_CLASSIFICATION_UNAVAILABLE"
                            else "Requested local Docling picture classification did not classify every detected picture."
                        ),
                        related_ids=[
                            str(value)
                            for value in picture_stage.get("unresolved_source_element_ids", [])
                        ],
                        evidence={
                            "stage_status": stage_status,
                            "detected_count": picture_stage.get("detected_count", 0),
                            "completed_count": picture_stage.get("completed_count", 0),
                            "unresolved_count": picture_stage.get("unresolved_count", 0),
                            "docling_version": docling_coverage.version,
                            "resolved_configuration": docling_coverage.configuration,
                        },
                        suggested_remediation=(
                            "Install or repair the pinned local picture-classifier assets, then rerun; no remote classifier is permitted."
                        ),
                    )
                )

    def has_classification_issue(code: str, classification_id: str) -> bool:
        return any(
            issue.code == code and classification_id in issue.related_ids for issue in issues
        )

    for classification in picture_classifications:
        related_ids = sorted(
            {
                classification.classification_id,
                classification.source_element_id,
                *([classification.raw_asset_id] if classification.raw_asset_id is not None else []),
                *(
                    [classification.canonical_figure_id]
                    if classification.canonical_figure_id is not None
                    else []
                ),
            }
        )
        warning_codes = set(classification.warnings)
        predictions = sorted(
            classification.picture_classifications,
            key=lambda value: (
                -value.confidence,
                value.classification_label.casefold(),
                (value.classifier_id or "").casefold(),
            ),
        )
        if (
            not classification.provenance_resolved
            or "PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED" in warning_codes
        ) and not has_classification_issue(
            "PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED",
            classification.classification_id,
        ):
            issues.append(
                QAIssue(
                    severity="warning",
                    code="PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED",
                    dimension="citation",
                    message=(
                        "A Docling picture classification could not be grounded reliably in "
                        "retained visual evidence."
                    ),
                    page_number=classification.page_number,
                    related_ids=related_ids,
                    evidence={
                        "bbox": (classification.bbox.as_list() if classification.bbox else None),
                        "source_provenance": [
                            value.model_dump(mode="json")
                            for value in classification.source_provenance
                        ],
                        "raw_asset_link_method": classification.raw_asset_link_method,
                        "canonical_figure_link_method": (
                            classification.canonical_figure_link_method
                        ),
                        "link_confidence": classification.link_confidence,
                        "unresolved_reason": classification.unresolved_reason,
                    },
                    suggested_remediation=(
                        "Inspect the Docling provenance box, raw visual asset, and original PDF "
                        "page before relying on the classification."
                    ),
                )
            )

        low_confidence = bool(predictions and predictions[0].confidence < 0.50)
        if (
            low_confidence or "PICTURE_CLASSIFICATION_LOW_CONFIDENCE" in warning_codes
        ) and not has_classification_issue(
            "PICTURE_CLASSIFICATION_LOW_CONFIDENCE",
            classification.classification_id,
        ):
            issues.append(
                QAIssue(
                    severity="warning",
                    code="PICTURE_CLASSIFICATION_LOW_CONFIDENCE",
                    dimension="citation",
                    message="The picture classification is below the conservative confidence threshold.",
                    page_number=classification.page_number,
                    related_ids=related_ids,
                    evidence={
                        "predictions": [value.model_dump(mode="json") for value in predictions],
                        "minimum_confidence": 0.50,
                    },
                    suggested_remediation=(
                        "Treat the label as advisory and inspect the original visual before "
                        "using it in citation-sensitive decisions."
                    ),
                )
            )

        conflicting_predictions = bool(
            len(predictions) > 1
            and predictions[0].classification_label.casefold()
            != predictions[1].classification_label.casefold()
            and predictions[0].confidence - predictions[1].confidence < 0.08
        )
        if (
            conflicting_predictions or "PICTURE_CLASSIFICATION_CONFLICT" in warning_codes
        ) and not has_classification_issue(
            "PICTURE_CLASSIFICATION_CONFLICT",
            classification.classification_id,
        ):
            issues.append(
                QAIssue(
                    severity="warning",
                    code="PICTURE_CLASSIFICATION_CONFLICT",
                    dimension="citation",
                    message="The picture classification has competing plausible labels or links.",
                    page_number=classification.page_number,
                    related_ids=related_ids,
                    evidence={
                        "predictions": [value.model_dump(mode="json") for value in predictions],
                        "conflict_margin": 0.08,
                        "warnings": sorted(warning_codes),
                    },
                    suggested_remediation=(
                        "Inspect classifier scores, visual provenance, and canonical-figure "
                        "membership; do not use one disputed label as a figure decision."
                    ),
                )
            )

    normalized_expected_artifacts = {
        value.replace("\\", "/").removeprefix("./")
        for value in expected_enrichment_artifacts or set()
    }
    normalized_registered_artifacts = {
        value.replace("\\", "/").removeprefix("./") for value in registered_artifact_paths or set()
    }
    missing_registry_artifacts = sorted(
        normalized_expected_artifacts - normalized_registered_artifacts
    )
    for relative_path in missing_registry_artifacts:
        issues.append(
            QAIssue(
                severity="error",
                code="ENRICHMENT_ARTIFACT_MISSING_FROM_REGISTRY",
                dimension="structural",
                message="A picture-classification artifact is missing from the artifact registry.",
                related_ids=[relative_path],
                evidence={"relative_path": relative_path},
                suggested_remediation=(
                    "Regenerate the artifact registry after all classification artifacts are written."
                ),
            )
        )

    diagnostics_by_page: dict[int, list[OrderDiagnosticRecord]] = {}
    for diagnostic in order_diagnostics:
        diagnostics_by_page.setdefault(diagnostic.page_number, []).append(diagnostic)
    unresolved_by_page: dict[int, list[SemanticMappingRecord]] = {}
    for mapping in semantic_mappings:
        if mapping.status != "matched":
            unresolved_by_page.setdefault(mapping.page_number, []).append(mapping)
    for page in pages:
        unresolved = unresolved_by_page.get(page.page_number, [])
        diagnostics = diagnostics_by_page.get(page.page_number, [])
        confidence = page.semantic_order_confidence
        if diagnostics or confidence is None or confidence < config.minimum_page_order_confidence:
            issues.append(
                QAIssue(
                    severity="warning",
                    code="READING_ORDER_COLUMN_INTERLEAVING_RISK",
                    message="Semantic reading order is unresolved or below the reliable confidence threshold.",
                    page_number=page.page_number,
                    related_ids=[
                        *[diagnostic.diagnostic_id for diagnostic in diagnostics],
                        *sorted(
                            {
                                mapping_id
                                for diagnostic in diagnostics
                                for mapping_id in diagnostic.related_mapping_ids
                            }
                        ),
                    ],
                    evidence={
                        "semantic_order_source": page.semantic_order_source,
                        "semantic_order_sources": page.semantic_order_sources,
                        "semantic_order_confidence": confidence,
                        "unresolved_semantic_mappings": len(unresolved),
                        "unresolved_mappings_are_context_only": True,
                        "mapping_reasons": sorted(
                            {mapping.reason for mapping in unresolved if mapping.reason}
                        ),
                        "diagnostics": [
                            diagnostic.model_dump(mode="json") for diagnostic in diagnostics
                        ],
                    },
                    suggested_remediation="Inspect the semantic-order overlay and reconcile unmatched evidence blocks.",
                )
            )

    for region in ocr_regions:
        outcome = str(region.parameters.get("outcome") or "")
        raw_residual_risk = region.parameters.get("residual_risk")
        residual_risk = (
            bool(raw_residual_risk)
            if isinstance(raw_residual_risk, bool)
            else not (region.ocr_succeeded and not region.low_confidence)
        )
        if not residual_risk:
            continue
        issues.append(
            QAIssue(
                severity="warning",
                code="RASTER_TEXT_RISK",
                message="A large raster region may contain text not reliably represented by native extraction.",
                page_number=region.page_number,
                related_ids=[region.region_id, *region.source_asset_ids],
                evidence={
                    "bbox": region.bbox.as_list(),
                    "image_area_ratio": region.image_area_ratio,
                    "overlapping_native_chars": region.overlapping_native_chars,
                    "ocr_attempted": region.ocr_attempted,
                    "ocr_succeeded": region.ocr_succeeded,
                    "ocr_confidence": region.confidence,
                    "ocr_outcome": outcome or None,
                    "residual_risk": residual_risk,
                    "usable_for_semantics": region.parameters.get("usable_for_semantics"),
                },
                suggested_remediation="Inspect the region render and rerun local OCR with an appropriate language or PSM.",
            )
        )

    for figure in canonical_figures:
        if "duplicate_risk" in figure.warnings:
            issues.append(
                QAIssue(
                    severity="warning",
                    code="FIGURE_DUPLICATE_RISK",
                    message="Multiple visual assets could not be confidently collapsed into one scholarly figure.",
                    page_number=figure.page_number,
                    related_ids=[figure.figure_id, *figure.asset_ids],
                    evidence={"warnings": figure.warnings},
                    suggested_remediation="Review asset hashes, bounding boxes, panels, and shared caption.",
                )
            )
        if "caption_association_risk" in figure.warnings:
            issues.append(
                QAIssue(
                    severity="warning",
                    code="FIGURE_CAPTION_ASSOCIATION_RISK",
                    message="Figure-to-caption association is spatially or semantically ambiguous.",
                    page_number=figure.page_number,
                    related_ids=[figure.figure_id, *figure.asset_ids],
                    evidence={"caption": figure.caption, "warnings": figure.warnings},
                    suggested_remediation="Inspect the canonical figure crop and caption distance/orientation.",
                )
            )

    for table in canonical_tables:
        structure_missing = not table.cells or any(
            warning in {"TABLE_STRUCTURE_MISSING", "OCR_DERIVED_UNSTRUCTURED_TABLE"}
            for warning in table.warnings
        )
        if structure_missing:
            issues.append(
                QAIssue(
                    severity="warning",
                    code="TABLE_STRUCTURE_MISSING",
                    message="A canonical table has no resolved cell grid.",
                    page_number=table.page_number,
                    related_ids=[table.table_id],
                    evidence={"caption": table.caption, "warnings": table.warnings},
                    suggested_remediation="Inspect the table crop and enable or repair local table-structure extraction.",
                )
            )
        if "TABLE_CAPTION_ASSOCIATION_RISK" in table.warnings:
            issues.append(
                QAIssue(
                    severity="warning",
                    code="TABLE_CAPTION_ASSOCIATION_RISK",
                    message="A structured table has no reliably associated scholarly caption.",
                    page_number=table.page_number,
                    related_ids=[table.table_id],
                    evidence={"caption": table.caption, "warnings": table.warnings},
                    suggested_remediation=(
                        "Inspect the table overlay and link the nearest valid table-caption block."
                    ),
                )
            )

    furniture_ids = {
        block.block_id for page in pages for block in page.blocks if block.excluded_from_semantic
    }
    for chunk in chunks:
        contamination = sorted(furniture_ids.intersection(chunk.block_ids))
        if contamination:
            issues.append(
                QAIssue(
                    severity="warning",
                    code="SEMANTIC_CHUNK_FURNITURE_CONTAMINATION",
                    message="A semantic chunk contains evidence classified as repeated page furniture.",
                    page_number=chunk.page_number,
                    related_ids=[chunk.chunk_id, *contamination],
                    evidence={"contaminating_block_ids": contamination},
                    suggested_remediation="Exclude header/footer/page-number/stamp roles and rebuild semantic chunks.",
                )
            )

    if config.require_complete_provenance:
        evidence_by_id = {block.block_id: block for page in pages for block in page.blocks}
        semantic_by_id = {block.semantic_block_id: block for block in semantic_blocks}
        ocr_ids = {region.region_id for region in ocr_regions}
        for semantic_item in semantic_blocks:
            missing_evidence = sorted(
                block_id
                for block_id in semantic_item.evidence_block_ids
                if block_id not in evidence_by_id
            )
            foreign_evidence = sorted(
                block_id
                for block_id in semantic_item.evidence_block_ids
                if block_id in evidence_by_id
                and evidence_by_id[block_id].page_number != semantic_item.page_number
            )
            missing_ocr = sorted(
                region_id for region_id in semantic_item.ocr_region_ids if region_id not in ocr_ids
            )
            evidence_bbox_values = {
                tuple(round(value, 4) for value in evidence_by_id[block_id].bbox.as_list())
                for block_id in semantic_item.evidence_block_ids
                if block_id in evidence_by_id
            }
            semantic_bbox_values = {
                tuple(round(value, 4) for value in bbox.as_list())
                for bbox in semantic_item.evidence_bboxes
            }
            bbox_mismatch = bool(
                semantic_item.evidence_block_ids
                and not semantic_bbox_values.issubset(evidence_bbox_values)
            )
            if missing_evidence or foreign_evidence or missing_ocr or bbox_mismatch:
                issues.append(
                    QAIssue(
                        severity="error",
                        code="SEMANTIC_PROVENANCE_INVALID",
                        message=(
                            f"Semantic block {semantic_item.semantic_block_id} has invalid "
                            "evidence-layer provenance."
                        ),
                        page_number=semantic_item.page_number,
                        related_ids=[
                            semantic_item.semantic_block_id,
                            *missing_evidence,
                            *foreign_evidence,
                            *missing_ocr,
                        ],
                        evidence={
                            "missing_evidence_block_ids": missing_evidence,
                            "foreign_evidence_block_ids": foreign_evidence,
                            "missing_ocr_region_ids": missing_ocr,
                            "bbox_mismatch": bbox_mismatch,
                        },
                        suggested_remediation=(
                            "Rebuild the reconciled layer and preserve exact page-local evidence IDs "
                            "and bounding boxes."
                        ),
                    )
                )

        for chunk in chunks:
            missing_semantic = sorted(
                semantic_id
                for semantic_id in chunk.semantic_block_ids
                if semantic_id not in semantic_by_id
            )
            missing_evidence = sorted(
                block_id for block_id in chunk.block_ids if block_id not in evidence_by_id
            )
            foreign_semantic = sorted(
                semantic_id
                for semantic_id in chunk.semantic_block_ids
                if semantic_id in semantic_by_id
                and semantic_by_id[semantic_id].page_number != chunk.page_number
            )
            bbox_mismatch_ids = sorted(
                block_id
                for block_id, raw_bbox in chunk.block_bboxes.items()
                if block_id not in evidence_by_id
                or [round(value, 4) for value in raw_bbox]
                != [round(value, 4) for value in evidence_by_id[block_id].bbox.as_list()]
            )
            invalid_ranges = [
                value
                for value in chunk.source_char_ranges
                if not isinstance(value.get("char_start"), int)
                or not isinstance(value.get("char_end"), int)
                or int(value["char_start"]) < 0
                or int(value["char_end"]) < int(value["char_start"])
            ]
            if (
                missing_semantic
                or missing_evidence
                or foreign_semantic
                or bbox_mismatch_ids
                or invalid_ranges
            ):
                issues.append(
                    QAIssue(
                        severity="error",
                        code="CHUNK_PROVENANCE_INVALID",
                        message=f"Chunk {chunk.chunk_id} has invalid source provenance.",
                        page_number=chunk.page_number,
                        chunk_id=chunk.chunk_id,
                        related_ids=[
                            chunk.chunk_id,
                            *missing_semantic,
                            *missing_evidence,
                            *foreign_semantic,
                            *bbox_mismatch_ids,
                        ],
                        evidence={
                            "missing_semantic_block_ids": missing_semantic,
                            "missing_evidence_block_ids": missing_evidence,
                            "foreign_semantic_block_ids": foreign_semantic,
                            "bbox_mismatch_block_ids": bbox_mismatch_ids,
                            "invalid_source_ranges": len(invalid_ranges),
                        },
                        suggested_remediation=(
                            "Rebuild page-safe chunks from validated semantic blocks and exact "
                            "evidence-layer bounding boxes."
                        ),
                    )
                )

    if not record_absolute_paths:
        for artifact in persisted_artifacts or []:
            if not artifact.exists() or not artifact.is_file():
                continue
            try:
                text = artifact.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            matches = sorted(set(_ABSOLUTE_PATH.findall(text)))
            if matches:
                issues.append(
                    QAIssue(
                        severity="warning",
                        code="ABSOLUTE_PATH_DISCLOSURE",
                        message="A persisted artifact discloses an absolute user or source path.",
                        evidence={"artifact": artifact.name, "matches": matches[:5]},
                        suggested_remediation="Persist basenames and processing-root-relative paths only.",
                    )
                )

    return issues


_CODE_DIMENSIONS: dict[str, str] = {
    "PAGE_COUNT_MISMATCH": "structural",
    "NONCONTIGUOUS_PAGE_NUMBERS": "structural",
    "CHUNK_UNKNOWN_PAGE": "structural",
    "CHUNK_CROSSES_PAGE": "structural",
    "MISSING_PRIMARY_CORPUS": "structural",
    "PAGE_MARKER_COUNT_MISMATCH": "structural",
    "BLOCK_OUTSIDE_PAGE": "structural",
    "SEMANTIC_PROVENANCE_INVALID": "structural",
    "CHUNK_PROVENANCE_INVALID": "structural",
    "DOCLING_PAGE_COVERAGE_MISMATCH": "completeness",
    "EMPTY_PAGE_TEXT": "completeness",
    "MANY_REPLACEMENT_CHARACTERS": "completeness",
    "REPEATED_PAGE_TEXT": "completeness",
    "RASTER_TEXT_RISK": "completeness",
    "TABLE_STRUCTURE_MISSING": "completeness",
    "TABLE_CAPTION_ASSOCIATION_RISK": "citation",
    "READING_ORDER_COLUMN_INTERLEAVING_RISK": "semantic",
    "SEMANTIC_CHUNK_FURNITURE_CONTAMINATION": "semantic",
    "FIGURE_DUPLICATE_RISK": "semantic",
    "FIGURE_CAPTION_ASSOCIATION_RISK": "semantic",
    "PICTURE_CLASSIFICATION_UNAVAILABLE": "completeness",
    "PICTURE_CLASSIFICATION_FAILED": "completeness",
    "PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED": "citation",
    "PICTURE_CLASSIFICATION_LOW_CONFIDENCE": "citation",
    "PICTURE_CLASSIFICATION_CONFLICT": "citation",
    "ENRICHMENT_ARTIFACT_MISSING_FROM_REGISTRY": "structural",
    "ABSOLUTE_PATH_DISCLOSURE": "privacy",
}

_PAGE_WIDE_CHUNK_CODES = {
    "EMPTY_PAGE_TEXT",
    "MANY_REPLACEMENT_CHARACTERS",
    "RASTER_TEXT_RISK",
    "READING_ORDER_COLUMN_INTERLEAVING_RISK",
    "BLOCK_OUTSIDE_PAGE",
    "SEMANTIC_PROVENANCE_INVALID",
}


def _prepare_issues(issues: list[QAIssue]) -> list[QAIssue]:
    for issue in issues:
        dimension = _CODE_DIMENSIONS.get(issue.code)
        if dimension is not None:
            issue.dimension = dimension  # type: ignore[assignment]
        if issue.scope is None:
            issue.scope = "chunk" if issue.chunk_id else "page" if issue.page_number else "document"
    return issues


def _quality_values(issues: list[QAIssue]) -> tuple[bool, bool, bool, bool]:
    dimensions = {issue.dimension for issue in issues}
    structurally_valid = "structural" not in dimensions
    extraction_complete = structurally_valid and "completeness" not in dimensions
    semantic_order_reliable = structurally_valid and "semantic" not in dimensions
    citation_ready = (
        structurally_valid
        and extraction_complete
        and semantic_order_reliable
        and "citation" not in dimensions
        and "privacy" not in dimensions
    )
    return (
        structurally_valid,
        extraction_complete,
        semantic_order_reliable,
        citation_ready,
    )


def derive_quality_summary(issues: list[QAIssue]) -> QualitySummary:
    prepared = _prepare_issues(issues)
    structural, complete, semantic, ready = _quality_values(prepared)
    codes = sorted({issue.code for issue in prepared})
    return QualitySummary(
        structurally_valid=structural,
        extraction_complete=complete,
        semantic_order_reliable=semantic,
        citation_ready=ready,
        issue_ids=[issue.issue_id for issue in prepared],
        issue_codes=codes,
        reasons=[f"{issue.dimension}:{issue.code}" for issue in prepared],
    )


def derive_scoped_quality_assessments(
    issues: list[QAIssue],
    pages: list[PageRecord],
    chunks: list[ChunkRecord],
) -> tuple[QualitySummary, list[ScopedQualityAssessment]]:
    """Derive document, page, and chunk quality from one impact registry."""

    prepared = _prepare_issues(issues)
    document_quality = derive_quality_summary(prepared)
    assessments: list[ScopedQualityAssessment] = [
        ScopedQualityAssessment(
            assessment_id="QUALITY-DOCUMENT",
            scope="document",
            **document_quality.model_dump(mode="python"),
        )
    ]
    document_structural = [
        issue for issue in prepared if issue.scope == "document" and issue.dimension == "structural"
    ]
    for page in pages:
        scoped = [
            issue
            for issue in prepared
            if issue.page_number == page.page_number or issue in document_structural
        ]
        structural, complete, semantic, ready = _quality_values(scoped)
        assessment = ScopedQualityAssessment(
            assessment_id=f"QUALITY-P{page.page_number:04d}",
            scope="page",
            page_number=page.page_number,
            structurally_valid=structural,
            extraction_complete=complete,
            semantic_order_reliable=semantic,
            citation_ready=ready,
            issue_ids=[issue.issue_id for issue in scoped],
            issue_codes=sorted({issue.code for issue in scoped}),
            reasons=[f"{issue.dimension}:{issue.code}" for issue in scoped],
        )
        page.quality = assessment
        assessments.append(assessment)

    for chunk in chunks:
        chunk_ids = {
            chunk.chunk_id,
            *chunk.block_ids,
            *chunk.semantic_block_ids,
            *chunk.ocr_region_ids,
        }
        scoped = [
            issue
            for issue in prepared
            if issue in document_structural
            or issue.chunk_id == chunk.chunk_id
            or bool(chunk_ids.intersection(issue.related_ids))
            or (issue.page_number == chunk.page_number and issue.code in _PAGE_WIDE_CHUNK_CODES)
        ]
        structural, complete, semantic, ready = _quality_values(scoped)
        assessment = ScopedQualityAssessment(
            assessment_id=f"QUALITY-{chunk.chunk_id}",
            scope="chunk",
            page_number=chunk.page_number,
            chunk_id=chunk.chunk_id,
            structurally_valid=structural,
            extraction_complete=complete,
            semantic_order_reliable=semantic,
            citation_ready=ready,
            issue_ids=[issue.issue_id for issue in scoped],
            issue_codes=sorted({issue.code for issue in scoped}),
            reasons=[f"{issue.dimension}:{issue.code}" for issue in scoped],
        )
        chunk.quality = assessment
        assessments.append(assessment)
    return document_quality, assessments
