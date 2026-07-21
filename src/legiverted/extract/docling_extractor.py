from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import json
import shutil
import warnings
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pymupdf

from legiverted.exceptions import DependencyUnavailableError, ProcessingError
from legiverted.models import ToolStatus
from legiverted.utils import (
    atomic_write_bytes,
    atomic_write_json,
    relative_posix,
    sha256_file,
    write_json,
    write_jsonl,
)

_PICTURE_CLASSIFIER_REVISION = "f859dfbff5c9916cd996942d4b0db7fa25808220"


def docling_available() -> bool:
    return importlib.util.find_spec("docling") is not None


@dataclass(frozen=True)
class DoclingRunResult:
    """Docling artifacts plus an explicit audit of physical-page coverage."""

    status: ToolStatus
    figures: list[dict[str, Any]]
    tables: list[dict[str, Any]]
    coverage: dict[str, Any] | None


def _walk(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _item_provenance_pages(doc_dict: dict[str, Any]) -> tuple[list[int], int]:
    """Return one-based pages represented by item provenance, not page containers."""

    pages: set[int] = set()
    provenance_item_count = 0
    for node in _walk(doc_dict):
        provenance = node.get("prov")
        if not isinstance(provenance, list):
            continue
        for item in provenance:
            if not isinstance(item, dict):
                continue
            page_number = item.get("page_no")
            if page_number is None:
                continue
            try:
                page_number = int(page_number)
            except (TypeError, ValueError):
                continue
            if page_number > 0:
                pages.add(page_number)
                provenance_item_count += 1
    return sorted(pages), provenance_item_count


def _source_page_count(input_pdf: Path) -> int:
    with pymupdf.open(input_pdf) as document:
        return len(document)


def _coverage_record(
    *,
    physical_page_count: int,
    pages_seen: list[int],
    provenance_item_count: int,
    docling_version: str | None,
    conversion_status: str,
    configuration: dict[str, Any],
    error: str | None = None,
) -> dict[str, Any]:
    requested_pages = set(range(1, physical_page_count + 1))
    represented_pages = set(pages_seen)
    missing_pages = sorted(requested_pages - represented_pages)
    unexpected_pages = sorted(represented_pages - requested_pages)
    coverage_ratio = (
        len(requested_pages & represented_pages) / physical_page_count
        if physical_page_count
        else 1.0
    )
    page_coverage_complete = not missing_pages and not unexpected_pages
    record: dict[str, Any] = {
        "schema_version": "3.0",
        "physical_page_count": physical_page_count,
        "requested_pages": sorted(requested_pages),
        "requested_range": [1, physical_page_count],
        "requested_page_count": physical_page_count,
        "pages_seen": sorted(represented_pages),
        "missing_pages": missing_pages,
        "unexpected_pages": unexpected_pages,
        "coverage_ratio": coverage_ratio,
        "page_coverage_complete": page_coverage_complete,
        "complete": page_coverage_complete and conversion_status == "success",
        "provenance_item_count": provenance_item_count,
        "conversion_status": conversion_status,
        "version": docling_version,
        "configuration": configuration,
        "batch_results": [],
        "reliable_pages": [],
        "unreliable_pages": sorted(represented_pages),
        "cache_key": None,
        "cache_hit": False,
        "error": error,
    }
    return record


def _distribution_versions(docling_version: str | None) -> dict[str, str | None]:
    versions: dict[str, str | None] = {"docling": docling_version}
    for distribution in ("docling-core", "docling-ibm-models"):
        try:
            versions[distribution] = importlib.metadata.version(distribution)
        except importlib.metadata.PackageNotFoundError:
            versions[distribution] = None
    return versions


def _enum_value(value: Any) -> Any:
    return getattr(value, "value", value)


def _resolved_model_metadata(options: Any) -> dict[str, Any] | None:
    model_spec = getattr(options, "model_spec", None)
    engine_options = getattr(options, "engine_options", None)
    if model_spec is None:
        return None
    engine_type = getattr(engine_options, "engine_type", None)
    repo_id = getattr(model_spec, "repo_id", None) or getattr(model_spec, "default_repo_id", None)
    revision = getattr(model_spec, "revision", None)
    get_repo_id = getattr(model_spec, "get_repo_id", None)
    if callable(get_repo_id) and engine_type is not None:
        with suppress(KeyError, TypeError, ValueError):
            repo_id = get_repo_id(engine_type)
    get_revision = getattr(model_spec, "get_revision", None)
    if callable(get_revision) and engine_type is not None:
        with suppress(KeyError, TypeError, ValueError):
            revision = get_revision(engine_type)
    metadata: dict[str, Any] = {
        "name": getattr(model_spec, "name", None),
        "repo_id": repo_id,
        "revision": revision,
        "engine_type": _enum_value(engine_type),
    }
    for setting in ("top_k", "compile_model", "torch_dtype"):
        if hasattr(engine_options, setting):
            metadata[setting] = _enum_value(getattr(engine_options, setting))
    if hasattr(options, "_keep_deprecated_annotations"):
        metadata["keep_deprecated_annotations"] = bool(options._keep_deprecated_annotations)
    return metadata


def _classifier_identifier(metadata: dict[str, Any] | None) -> str | None:
    """Return a portable classifier identifier without loading model weights."""

    if not metadata:
        return None
    name = str(metadata.get("name") or "").strip()
    repository = str(metadata.get("repo_id") or "").strip()
    revision = str(metadata.get("revision") or "").strip()
    if repository and revision:
        return f"{repository}@{revision}"
    return repository or name or None


def _configure_pipeline_options(
    pipeline_options: Any,
    *,
    classify_pictures: bool,
    picture_images_scale: float,
) -> None:
    if not 0.5 <= picture_images_scale <= 4.0:
        raise ValueError("picture_images_scale must be between 0.5 and 4.0")
    # All enrichment inference remains in-process. Docling's remote-service and
    # external-plugin escape hatches stay disabled regardless of profile.
    pipeline_options.do_ocr = False
    pipeline_options.do_table_structure = True
    pipeline_options.enable_remote_services = False
    pipeline_options.allow_external_plugins = False
    pipeline_options.generate_page_images = False
    # Docling 2.113 classifies directly from a page-backend crop. Persisting
    # picture images in the intermediate document is unnecessary and would
    # retain large image objects across page-batch concatenation.
    pipeline_options.generate_picture_images = False
    # ``images_scale`` also controls Docling page preprocessing. Preserve the
    # historical 1.0 structural cost when classification is disabled; the
    # configured picture scale remains recorded separately for cache truth.
    pipeline_options.images_scale = picture_images_scale if classify_pictures else 1.0
    pipeline_options.do_formula_enrichment = False
    pipeline_options.do_code_enrichment = False
    pipeline_options.do_picture_description = False
    pipeline_options.do_chart_extraction = False
    pipeline_options.do_picture_classification = classify_pictures
    # Compiled inference introduces a platform compiler dependency (for
    # example MSVC on Windows) without changing the classifier contract.
    pipeline_options.picture_classification_options.engine_options.compile_model = False
    pipeline_options.picture_classification_options._keep_deprecated_annotations = False
    pipeline_options.picture_classification_options.model_spec.revision = (
        _PICTURE_CLASSIFIER_REVISION
    )
    pipeline_options.ocr_batch_size = 1
    pipeline_options.layout_batch_size = 1
    pipeline_options.table_batch_size = 1
    pipeline_options.queue_max_size = 2
    pipeline_options.accelerator_options.num_threads = 2


def _configuration_record(
    *,
    pipeline_options: Any,
    docling_version: str,
    page_count: int,
    conversion_batch_size: int,
    requested_batches: list[tuple[int, int]],
    requested_picture_images_scale: float,
) -> dict[str, Any]:
    classifier_metadata = _resolved_model_metadata(
        getattr(pipeline_options, "picture_classification_options", None)
    )
    if classifier_metadata is not None:
        classifier_enabled = bool(pipeline_options.do_picture_classification)
        classifier_metadata["enabled"] = classifier_enabled
        classifier_metadata["crop_images_scale"] = (
            float(pipeline_options.images_scale) if classifier_enabled else None
        )
        classifier_metadata["generate_picture_images"] = False
    return {
        "pipeline_class": "legiverted.extract.docling_pipeline.LegivertedPdfPipeline",
        "package_versions": _distribution_versions(docling_version),
        "pipeline_options": {
            "do_ocr": False,
            "do_table_structure": True,
            "enable_remote_services": False,
            "allow_external_plugins": False,
            "generate_page_images": False,
            "generate_picture_images": False,
            "requested_picture_images_scale": requested_picture_images_scale,
            "images_scale": float(pipeline_options.images_scale),
            "do_formula_enrichment": bool(pipeline_options.do_formula_enrichment),
            "do_code_enrichment": bool(pipeline_options.do_code_enrichment),
            "do_picture_description": bool(pipeline_options.do_picture_description),
            "do_chart_extraction": bool(pipeline_options.do_chart_extraction),
            "do_picture_classification": bool(pipeline_options.do_picture_classification),
            "enrichment_stage_policy": (
                ["document_picture_classifier"]
                if pipeline_options.do_picture_classification
                else []
            ),
            "ocr_batch_size": 1,
            "layout_batch_size": 1,
            "table_batch_size": 1,
            "queue_max_size": 2,
            "accelerator_num_threads": 2,
        },
        "enrichment_models": {
            "picture_classification": classifier_metadata,
        },
        "conversion": {
            "page_range": [1, page_count],
            "page_batch_size": conversion_batch_size,
            "requested_batches": [list(page_range) for page_range in requested_batches],
            "max_num_pages": page_count,
            "raises_on_error": True,
        },
    }


def _stage_audit(
    *,
    requested: bool,
    detected_ids: list[str],
    completed_ids: list[str],
) -> dict[str, Any]:
    detected = sorted(set(detected_ids))
    completed = sorted(set(completed_ids)) if requested else []
    unresolved = sorted(set(detected) - set(completed)) if requested else []
    if not requested:
        status = "disabled"
    elif not detected:
        status = "not_applicable"
    elif unresolved:
        status = "failed"
    else:
        status = "success"
    return {
        "requested": requested,
        "status": status,
        "detected_count": len(detected),
        "completed_count": len(completed),
        "unresolved_count": len(unresolved),
        "unresolved_source_element_ids": unresolved,
    }


def _picture_classification_rows(
    item: dict[str, Any], *, classifier_id: str | None = None
) -> list[dict[str, Any]]:
    candidates: list[tuple[dict[str, Any], str | None]] = []
    meta = item.get("meta")
    if isinstance(meta, dict):
        classification = meta.get("classification")
        if isinstance(classification, dict):
            predictions = classification.get("predictions")
            if isinstance(predictions, list):
                candidates.extend(
                    (prediction, str(prediction.get("created_by") or "") or None)
                    for prediction in predictions
                    if isinstance(prediction, dict)
                )
    annotations = item.get("annotations")
    if not candidates and isinstance(annotations, list):
        for annotation in annotations:
            if not isinstance(annotation, dict) or annotation.get("kind") != "classification":
                continue
            predictions = annotation.get("predicted_classes")
            if not isinstance(predictions, list):
                continue
            annotation_classifier_id = (
                str(
                    annotation.get("created_by")
                    or annotation.get("classifier_id")
                    or annotation.get("provenance")
                    or ""
                )
                or None
            )
            candidates.extend(
                (prediction, annotation_classifier_id)
                for prediction in predictions
                if isinstance(prediction, dict)
            )

    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, float]] = set()
    for prediction, candidate_classifier_id in candidates:
        label = str(prediction.get("class_name") or "").strip()
        confidence = prediction.get("confidence")
        if not label or not isinstance(confidence, int | float):
            continue
        numeric_confidence = float(confidence)
        if not 0.0 <= numeric_confidence <= 1.0:
            continue
        # Docling 2.113 writes the same prediction to the primary ``meta``
        # field and its deprecated ``annotations`` mirror. Primary metadata is
        # visited first and wins even when the two classifier strings differ.
        key = (label.casefold(), numeric_confidence)
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "classification_label": label,
                "confidence": numeric_confidence,
                "classifier_id": classifier_id or candidate_classifier_id,
            }
        )
    rows.sort(
        key=lambda row: (
            -float(row["confidence"]),
            str(row["classification_label"]).casefold(),
            str(row.get("classifier_id") or ""),
        )
    )
    return rows


def _picture_has_classification(item: dict[str, Any]) -> bool:
    return bool(_picture_classification_rows(item))


def _audit_docling_enrichments(
    doc_dict: dict[str, Any],
    *,
    classify_pictures: bool,
) -> dict[str, Any]:
    pictures = doc_dict.get("pictures")
    picture_items = [
        item for item in (pictures if isinstance(pictures, list) else []) if isinstance(item, dict)
    ]

    def source_id(item: dict[str, Any], collection: str, index: int) -> str:
        return str(item.get("self_ref") or f"#/{collection}/{index}")

    picture_ids = [source_id(item, "pictures", index) for index, item in enumerate(picture_items)]
    classified_picture_ids = [
        source_id(item, "pictures", index)
        for index, item in enumerate(picture_items)
        if _picture_has_classification(item)
    ]
    stages = {
        "picture_classification": _stage_audit(
            requested=classify_pictures,
            detected_ids=picture_ids,
            completed_ids=classified_picture_ids,
        ),
    }
    return {
        "complete": all(
            stage["status"] in {"disabled", "not_applicable", "success"}
            for stage in stages.values()
        ),
        "stages": stages,
    }


def _failed_enrichment_audit(
    *,
    classify_pictures: bool,
    status: str,
) -> dict[str, Any]:
    stages: dict[str, Any] = {}
    for name, requested in (("picture_classification", classify_pictures),):
        stages[name] = {
            "requested": requested,
            "status": status if requested else "disabled",
            "detected_count": 0,
            "completed_count": 0,
            "unresolved_count": 0,
            "unresolved_source_element_ids": [],
        }
    return {
        "complete": not any(stage["requested"] for stage in stages.values()),
        "stages": stages,
    }


def _docling_cache_key(
    input_pdf: Path,
    version: str,
    configuration: dict[str, Any],
) -> str:
    payload = {
        "cache_version": 2,
        "source_sha256": sha256_file(input_pdf),
        "docling_version": version,
        "configuration": configuration,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _load_docling_components() -> tuple[Any, Any, Any, Any, Any]:
    """Load the optional integration lazily and keep unit tests dependency-light."""

    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    from legiverted.extract.docling_pipeline import LegivertedPdfPipeline

    return (
        InputFormat,
        PdfPipelineOptions,
        DocumentConverter,
        PdfFormatOption,
        LegivertedPdfPipeline,
    )


def _new_pipeline_options(pipeline_options_type: Any) -> Any:
    """Build Docling options without materializing forbidden VLM defaults.

    Docling 2.113's normal ``PdfPipelineOptions()`` constructor deep-copies
    option objects for formula/code, picture-description, and chart VLMs even
    when their corresponding ``do_*`` flags are false.  The restricted
    Legiverted pipeline never consumes those fields, so construct the Pydantic
    model with them explicitly absent instead.  Test doubles are permitted a
    plain constructor; a real Docling class without this safe construction
    mechanism is rejected rather than silently weakening policy.
    """

    model_construct = getattr(pipeline_options_type, "model_construct", None)
    if callable(model_construct):
        return model_construct(
            code_formula_options=None,
            picture_description_options=None,
            chart_extraction_options=None,
        )
    if str(getattr(pipeline_options_type, "__module__", "")).startswith("docling."):
        raise ProcessingError(
            "Installed Docling cannot construct PDF options without forbidden VLM defaults."
        )
    return pipeline_options_type()


def _status_value(result: Any) -> str:
    raw_status = getattr(result, "status", "unknown")
    return str(getattr(raw_status, "value", raw_status))


def _page_ranges(page_count: int, batch_size: int) -> list[tuple[int, int]]:
    return [
        (start, min(start + batch_size - 1, page_count))
        for start in range(1, page_count + 1, batch_size)
    ]


def _merge_docling_documents(documents: list[Any]) -> Any:
    if not documents:
        return None
    concatenate = getattr(type(documents[0]), "concatenate", None)
    if not callable(concatenate):
        raise ProcessingError("Installed Docling document API cannot concatenate page batches.")
    return concatenate(documents)


def _concatenated_to_physical_page_map(documents: list[Any]) -> dict[int, int]:
    """Mirror Docling's concatenation offsets so gaps can be restored afterward."""

    mapping: dict[int, int] = {}
    current_max_page = 0
    for document in documents:
        raw_pages = getattr(document, "pages", {})
        if isinstance(raw_pages, dict):
            physical_pages = sorted(int(page_number) for page_number in raw_pages)
        else:
            physical_pages = []
        if not physical_pages:
            continue
        page_delta = current_max_page - min(physical_pages) + 1
        concatenated_pages = [page_number + page_delta for page_number in physical_pages]
        mapping.update(dict(zip(concatenated_pages, physical_pages, strict=True)))
        current_max_page = max(concatenated_pages)
    return mapping


def _restore_physical_page_numbers(
    doc_dict: dict[str, Any], concatenated_to_physical: dict[int, int]
) -> None:
    """Undo Docling's gap-closing page renumbering after batched concatenation."""

    if not concatenated_to_physical:
        return
    for node in _walk(doc_dict):
        page_number = node.get("page_no")
        if page_number is None:
            continue
        try:
            numeric_page_number = int(page_number)
        except (TypeError, ValueError):
            continue
        if numeric_page_number in concatenated_to_physical:
            node["page_no"] = concatenated_to_physical[numeric_page_number]

    raw_pages = doc_dict.get("pages")
    if isinstance(raw_pages, dict):
        restored_pages: dict[str, Any] = {}
        for raw_page_number, page_record in raw_pages.items():
            try:
                numeric_page_number = int(raw_page_number)
            except (TypeError, ValueError):
                restored_pages[str(raw_page_number)] = page_record
                continue
            physical_page_number = concatenated_to_physical.get(
                numeric_page_number, numeric_page_number
            )
            restored_pages[str(physical_page_number)] = page_record
        doc_dict["pages"] = restored_pages


def _bbox_from_prov(
    prov: dict[str, Any], page_height: float
) -> tuple[float, float, float, float] | None:
    bbox = prov.get("bbox")
    if not isinstance(bbox, dict):
        return None
    left_raw = bbox.get("l", bbox.get("left"))
    right_raw = bbox.get("r", bbox.get("right"))
    top_raw = bbox.get("t", bbox.get("top"))
    bottom_raw = bbox.get("b", bbox.get("bottom"))
    if any(value is None for value in (left_raw, right_raw, top_raw, bottom_raw)):
        return None
    assert left_raw is not None
    assert right_raw is not None
    assert top_raw is not None
    assert bottom_raw is not None
    try:
        left = float(left_raw)
        right = float(right_raw)
        top = float(top_raw)
        bottom = float(bottom_raw)
    except (TypeError, ValueError):
        return None
    origin = str(prov.get("coord_origin", bbox.get("coord_origin", "TOPLEFT"))).upper()
    if "BOTTOM" in origin:
        y0 = page_height - top
        y1 = page_height - bottom
        top, bottom = min(y0, y1), max(y0, y1)
    else:
        top, bottom = min(top, bottom), max(top, bottom)
    return left, top, right, bottom


def _materialize_visual_items(
    doc_dict: dict[str, Any],
    source_pdf: Path,
    output_root: Path,
    figures_dir: Path,
    tables_dir: Path,
    *,
    classifier_id: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    figure_rows: list[dict[str, Any]] = []
    table_rows: list[dict[str, Any]] = []
    counters = {"picture": 0, "table": 0}

    with pymupdf.open(source_pdf) as document:
        for node in _walk(doc_dict):
            label = str(node.get("label", "")).lower()
            if label not in {"picture", "table"}:
                continue
            prov_list = node.get("prov")
            if not isinstance(prov_list, list) or not prov_list:
                continue
            prov = prov_list[0]
            if not isinstance(prov, dict):
                continue
            page_no = prov.get("page_no")
            if page_no is None:
                continue
            try:
                page_number = int(page_no)
            except (TypeError, ValueError):
                continue
            if page_number < 1 or page_number > len(document):
                continue
            page = document[page_number - 1]
            bbox = _bbox_from_prov(prov, float(page.rect.height))
            if bbox is None:
                continue
            rect = pymupdf.Rect(*bbox) & page.rect
            if rect.is_empty or rect.width < 1 or rect.height < 1:
                continue
            counters[label] += 1
            item_id = f"DOCLING-{label.upper()}-{counters[label]:04d}"
            destination_dir = figures_dir if label == "picture" else tables_dir
            destination_dir.mkdir(parents=True, exist_ok=True)
            target = destination_dir / f"{item_id.lower()}.png"
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), clip=rect, alpha=False)
            pixmap.save(target)
            row = {
                "item_id": item_id,
                "source": "docling_provenance_crop",
                "label": label,
                "page_number": page_number,
                "bbox": [float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)],
                "path": relative_posix(target, output_root),
                "self_ref": node.get("self_ref"),
                "text": node.get("text"),
                "captions": node.get("captions"),
            }
            if label == "picture":
                classifications = _picture_classification_rows(node, classifier_id=classifier_id)
                row.update(
                    {
                        "source_element_id": node.get("self_ref"),
                        "docling_provenance": prov_list,
                        "picture_classifications": classifications,
                        "classification_provenance_resolved": bool(
                            classifications and node.get("self_ref")
                        ),
                    }
                )
                figure_rows.append(row)
            else:
                table_rows.append(row)
    return figure_rows, table_rows


def run_docling_detailed(
    input_pdf: Path,
    extractor_dir: Path,
    output_root: Path,
    figures_dir: Path,
    tables_dir: Path,
    *,
    enabled: bool,
    required: bool,
    source_page_count: int | None = None,
    page_batch_size: int = 1,
    cache_enabled: bool = True,
    cache_dir: Path | None = None,
    classify_pictures: bool = False,
    picture_images_scale: float = 2.0,
) -> DoclingRunResult:
    available = docling_available()
    status = ToolStatus(name="docling", enabled=enabled, available=available, required=required)
    if not enabled:
        status.detail = "disabled by configuration"
        if required:
            raise DependencyUnavailableError(
                "Docling is required by the active profile but was disabled."
            )
        if classify_pictures:
            page_count = (
                source_page_count
                if source_page_count is not None
                else _source_page_count(input_pdf)
            )
            if page_count < 1:
                raise ProcessingError("Docling cannot process a PDF with no physical pages.")
            docling_version: str | None = None
            if available:
                with suppress(importlib.metadata.PackageNotFoundError):
                    docling_version = importlib.metadata.version("docling")
            enrichment_status = _failed_enrichment_audit(
                classify_pictures=True,
                status="unavailable",
            )
            coverage = _coverage_record(
                physical_page_count=page_count,
                pages_seen=[],
                provenance_item_count=0,
                docling_version=docling_version,
                conversion_status="disabled",
                configuration={
                    "pipeline_class": ("legiverted.extract.docling_pipeline.LegivertedPdfPipeline"),
                    "availability": {
                        "installed": available,
                        "enabled": False,
                        "required": False,
                    },
                    "package_versions": _distribution_versions(docling_version),
                    "pipeline_options": {
                        "do_formula_enrichment": False,
                        "do_code_enrichment": False,
                        "do_picture_description": False,
                        "do_chart_extraction": False,
                        "do_picture_classification": True,
                        "generate_picture_images": False,
                        "requested_picture_images_scale": picture_images_scale,
                        "images_scale": picture_images_scale,
                        "enable_remote_services": False,
                        "allow_external_plugins": False,
                    },
                    "enrichment_models": {"picture_classification": None},
                    "conversion": {
                        "page_range": [1, page_count],
                        "max_num_pages": page_count,
                    },
                },
                error="Docling was disabled while picture classification was configured.",
            )
            coverage["enrichment_status"] = enrichment_status
            coverage["enrichments_complete"] = False
            extractor_dir.mkdir(parents=True, exist_ok=True)
            write_json(extractor_dir / "coverage.json", coverage)
            return DoclingRunResult(
                status=status,
                figures=[],
                tables=[],
                coverage=coverage,
            )
        return DoclingRunResult(status=status, figures=[], tables=[], coverage=None)

    page_count = (
        source_page_count if source_page_count is not None else _source_page_count(input_pdf)
    )
    if page_count < 1:
        raise ProcessingError("Docling cannot process a PDF with no physical pages.")

    if not available:
        status.detail = "Docling is not installed. Run scripts/install_full.sh or install requirements/docling.txt."
        enrichment_status = _failed_enrichment_audit(
            classify_pictures=classify_pictures,
            status="unavailable",
        )
        coverage = _coverage_record(
            physical_page_count=page_count,
            pages_seen=[],
            provenance_item_count=0,
            docling_version=None,
            conversion_status="unavailable",
            configuration={
                "pipeline_class": ("legiverted.extract.docling_pipeline.LegivertedPdfPipeline"),
                "availability": {
                    "installed": False,
                    "enabled": True,
                    "required": required,
                },
                "package_versions": _distribution_versions(None),
                "pipeline_options": {
                    "do_formula_enrichment": False,
                    "do_code_enrichment": False,
                    "do_picture_description": False,
                    "do_chart_extraction": False,
                    "do_picture_classification": classify_pictures,
                    "generate_picture_images": False,
                    "requested_picture_images_scale": picture_images_scale,
                    "images_scale": picture_images_scale if classify_pictures else 1.0,
                    "enable_remote_services": False,
                    "allow_external_plugins": False,
                },
                "enrichment_models": {
                    "picture_classification": None,
                },
                "conversion": {
                    "page_range": [1, page_count],
                    "max_num_pages": page_count,
                },
            },
            error=status.detail,
        )
        coverage["enrichment_status"] = enrichment_status
        coverage["enrichments_complete"] = enrichment_status["complete"]
        extractor_dir.mkdir(parents=True, exist_ok=True)
        write_json(extractor_dir / "coverage.json", coverage)
        if required:
            raise DependencyUnavailableError(
                f"Docling is required by the active profile but is unavailable. {status.detail}"
            )
        return DoclingRunResult(status=status, figures=[], tables=[], coverage=coverage)

    extractor_dir.mkdir(parents=True, exist_ok=True)
    docling_version = importlib.metadata.version("docling")
    status.version = docling_version
    conversion_batch_size = page_batch_size
    requested_batches = _page_ranges(page_count, conversion_batch_size)
    converter_invoked = False
    try:
        (
            InputFormat,
            PdfPipelineOptions,
            DocumentConverter,
            PdfFormatOption,
            LegivertedPdfPipeline,
        ) = _load_docling_components()
        pipeline_options = _new_pipeline_options(PdfPipelineOptions)
        _configure_pipeline_options(
            pipeline_options,
            classify_pictures=classify_pictures,
            picture_images_scale=picture_images_scale,
        )
        configuration = _configuration_record(
            pipeline_options=pipeline_options,
            docling_version=docling_version,
            page_count=page_count,
            conversion_batch_size=conversion_batch_size,
            requested_batches=requested_batches,
            requested_picture_images_scale=picture_images_scale,
        )
    except Exception as exc:
        exception_type = type(exc).__name__
        status.detail = f"Docling failed with {exception_type}."
        enrichment_status = _failed_enrichment_audit(
            classify_pictures=classify_pictures,
            status="unavailable",
        )
        configuration = {
            "pipeline_class": "legiverted.extract.docling_pipeline.LegivertedPdfPipeline",
            "package_versions": _distribution_versions(docling_version),
            "pipeline_options": {
                "do_formula_enrichment": False,
                "do_code_enrichment": False,
                "do_picture_description": False,
                "do_chart_extraction": False,
                "do_picture_classification": classify_pictures,
                "generate_picture_images": False,
                "requested_picture_images_scale": picture_images_scale,
                "images_scale": picture_images_scale if classify_pictures else 1.0,
                "enable_remote_services": False,
                "allow_external_plugins": False,
            },
            "enrichment_models": {
                "picture_classification": None,
            },
            "conversion": {
                "page_range": [1, page_count],
                "page_batch_size": conversion_batch_size,
                "requested_batches": [list(value) for value in requested_batches],
                "max_num_pages": page_count,
                "raises_on_error": True,
            },
        }
        coverage = _coverage_record(
            physical_page_count=page_count,
            pages_seen=[],
            provenance_item_count=0,
            docling_version=docling_version,
            conversion_status="exception",
            configuration=configuration,
            error=exception_type,
        )
        coverage["enrichment_status"] = enrichment_status
        coverage["enrichments_complete"] = enrichment_status["complete"]
        write_json(extractor_dir / "coverage.json", coverage)
        if required:
            raise ProcessingError(status.detail) from exc
        return DoclingRunResult(status=status, figures=[], tables=[], coverage=coverage)

    cache_key = _docling_cache_key(input_pdf, docling_version, configuration)
    classifier_metadata = configuration["enrichment_models"]["picture_classification"]
    classifier_id = _classifier_identifier(
        classifier_metadata if isinstance(classifier_metadata, dict) else None
    )
    active_cache = cache_dir or output_root.parent / ".legiverted-cache" / "docling"
    cache_root = active_cache / cache_key
    cached_document = cache_root / "document.json"
    cached_markdown = cache_root / "document.md"
    cached_coverage = cache_root / "coverage.json"
    if cache_enabled and all(
        path.is_file() for path in (cached_document, cached_markdown, cached_coverage)
    ):
        try:
            cached_record = json.loads(cached_coverage.read_text(encoding="utf-8"))
            cached_doc_dict = json.loads(cached_document.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            cached_record = None
            cached_doc_dict = None
        if (
            isinstance(cached_record, dict)
            and isinstance(cached_doc_dict, dict)
            and cached_record.get("complete") is True
            and cached_record.get("enrichments_complete") is True
            and int(cached_record.get("physical_page_count", 0)) == page_count
        ):
            coverage = dict(cached_record)
            coverage["cache_key"] = cache_key
            coverage["cache_hit"] = True
            coverage.setdefault("error", None)
            write_json(extractor_dir / "document.json", cached_doc_dict)
            shutil.copy2(cached_markdown, extractor_dir / "document.md")
            write_json(extractor_dir / "coverage.json", coverage)
            figures, tables = _materialize_visual_items(
                cached_doc_dict,
                input_pdf,
                output_root,
                figures_dir,
                tables_dir,
                classifier_id=classifier_id,
            )
            write_jsonl(extractor_dir / "figures.jsonl", figures)
            write_jsonl(extractor_dir / "tables.jsonl", tables)
            status.executed = True
            status.detail = (
                f"Loaded complete {page_count}/{page_count} Docling page provenance "
                f"from deterministic cache and materialized {len(figures)} figures and "
                f"{len(tables)} tables."
            )
            return DoclingRunResult(
                status=status,
                figures=figures,
                tables=tables,
                coverage=coverage,
            )
    try:
        converter = DocumentConverter(
            format_options={
                InputFormat.PDF: PdfFormatOption(
                    pipeline_options=pipeline_options,
                    pipeline_cls=LegivertedPdfPipeline,
                ),
            }
        )
        converter_invoked = True
        documents: list[Any] = []
        batch_results: list[dict[str, Any]] = []
        for page_range in requested_batches:
            try:
                # Docling 2.113 still reads its own deprecated
                # ``generate_table_images`` compatibility property while
                # constructing the standard pipeline, even though Legiverted
                # neither configures nor calls that API.  Suppress only this
                # upstream warning so warnings-as-errors remains effective for
                # Legiverted and every unrelated deprecation.
                with warnings.catch_warnings():
                    warnings.filterwarnings(
                        "ignore",
                        message=r"This field is deprecated\. Use `generate_page_images=True`.*",
                        category=DeprecationWarning,
                        module=r"docling\.pipeline\.standard_pdf_pipeline",
                    )
                    result = converter.convert(
                        input_pdf,
                        raises_on_error=True,
                        max_num_pages=page_count,
                        page_range=page_range,
                    )
            except Exception as exc:
                batch_results.append(
                    {
                        "page_range": list(page_range),
                        "status": "exception",
                        "error_type": type(exc).__name__,
                    }
                )
                continue
            documents.append(result.document)
            result_errors = getattr(result, "errors", [])
            batch_results.append(
                {
                    "page_range": list(page_range),
                    "status": _status_value(result),
                    "error_count": len(result_errors) if isinstance(result_errors, list) else 0,
                }
            )

        # The converter owns the initialized classifier and structural models.
        # Release it as soon as the last bounded batch has finished; exported
        # Docling documents below contain no live model/page-backend objects.
        del converter

        concatenated_to_physical = _concatenated_to_physical_page_map(documents)
        document = _merge_docling_documents(documents)
        if document is None:
            doc_dict: dict[str, Any] = {}
            markdown = ""
        else:
            doc_dict = document.export_to_dict()
            _restore_physical_page_numbers(doc_dict, concatenated_to_physical)
            markdown = document.export_to_markdown()
        enrichment_status = _audit_docling_enrichments(
            doc_dict,
            classify_pictures=classify_pictures,
        )
        pages_seen, provenance_item_count = _item_provenance_pages(doc_dict)
        batch_statuses = [str(batch["status"]) for batch in batch_results]
        if batch_statuses and all(batch_status == "success" for batch_status in batch_statuses):
            conversion_status = "success"
        elif any(batch_status in {"success", "partial_success"} for batch_status in batch_statuses):
            conversion_status = "partial_success"
        else:
            conversion_status = "failure"
        coverage = _coverage_record(
            physical_page_count=page_count,
            pages_seen=pages_seen,
            provenance_item_count=provenance_item_count,
            docling_version=docling_version,
            conversion_status=conversion_status,
            configuration=configuration,
        )
        if classify_pictures and not coverage["complete"]:
            # ``not_applicable`` is truthful only after every requested page
            # was successfully examined. A failed/partial conversion cannot
            # establish that the missing pages contained no pictures.
            picture_stage = enrichment_status["stages"]["picture_classification"]
            picture_stage["status"] = "failed"
            picture_stage["evaluation_complete"] = False
            enrichment_status["complete"] = False
        coverage["batch_results"] = batch_results
        reliable_pages = sorted(
            {
                page_number
                for batch in batch_results
                if str(batch.get("status")) == "success"
                for page_number in range(
                    int(batch["page_range"][0]), int(batch["page_range"][1]) + 1
                )
                if page_number in pages_seen
            }
        )
        coverage["reliable_pages"] = reliable_pages
        coverage["unreliable_pages"] = sorted(set(range(1, page_count + 1)) - set(reliable_pages))
        coverage["cache_key"] = cache_key
        coverage["cache_hit"] = False
        coverage["enrichment_status"] = enrichment_status
        coverage["enrichments_complete"] = enrichment_status["complete"]
        write_json(extractor_dir / "document.json", doc_dict)
        (extractor_dir / "document.md").write_text(markdown, encoding="utf-8", newline="\n")
        write_json(extractor_dir / "coverage.json", coverage)
        if cache_enabled and coverage["complete"] and enrichment_status["complete"]:
            atomic_write_json(cached_document, doc_dict)
            atomic_write_bytes(cached_markdown, markdown.encode("utf-8"))
            atomic_write_json(cached_coverage, coverage)
        figures, tables = _materialize_visual_items(
            doc_dict,
            input_pdf,
            output_root,
            figures_dir,
            tables_dir,
            classifier_id=classifier_id,
        )
        write_jsonl(extractor_dir / "figures.jsonl", figures)
        write_jsonl(extractor_dir / "tables.jsonl", tables)
        status.executed = True
        page_coverage_complete = bool(coverage["page_coverage_complete"])
        conversion_successful = conversion_status == "success"
        enrichments_complete = bool(enrichment_status["complete"])
        if not page_coverage_complete:
            status.detail = (
                "DOCLING_PAGE_COVERAGE_MISMATCH: "
                f"requested pages 1-{page_count}, saw {pages_seen}, "
                f"missing {coverage['missing_pages']}."
            )
            if required:
                raise ProcessingError(status.detail)
        elif not conversion_successful:
            status.detail = (
                f"Docling conversion did not report success: conversion_status={conversion_status}."
            )
            if required:
                raise ProcessingError(status.detail)
        elif not enrichments_complete:
            failed_stages = sorted(
                name
                for name, stage in enrichment_status["stages"].items()
                if stage["status"] == "failed"
            )
            status.detail = (
                "DOCLING_ENRICHMENT_FAILED: requested enrichment did not produce "
                f"groundable output for {', '.join(failed_stages)}."
            )
            if required:
                raise ProcessingError(status.detail)
        else:
            status.detail = (
                f"Exported Docling JSON/Markdown with complete {page_count}/{page_count} "
                f"page provenance and materialized {len(figures)} figures and {len(tables)} tables."
            )
        return DoclingRunResult(
            status=status,
            figures=figures,
            tables=tables,
            coverage=coverage,
        )
    except ProcessingError:
        raise
    except Exception as exc:
        exception_type = type(exc).__name__
        status.detail = f"Docling failed with {exception_type}."
        status.executed = converter_invoked
        coverage = _coverage_record(
            physical_page_count=page_count,
            pages_seen=[],
            provenance_item_count=0,
            docling_version=docling_version,
            conversion_status="exception",
            configuration=configuration,
            error=exception_type,
        )
        enrichment_status = _failed_enrichment_audit(
            classify_pictures=classify_pictures,
            status="failed",
        )
        coverage["enrichment_status"] = enrichment_status
        coverage["enrichments_complete"] = enrichment_status["complete"]
        write_json(extractor_dir / "coverage.json", coverage)
        if required:
            raise ProcessingError(status.detail) from exc
        return DoclingRunResult(status=status, figures=[], tables=[], coverage=coverage)


def run_docling(
    input_pdf: Path,
    extractor_dir: Path,
    output_root: Path,
    figures_dir: Path,
    tables_dir: Path,
    *,
    enabled: bool,
    required: bool,
    source_page_count: int | None = None,
) -> tuple[ToolStatus, list[dict[str, Any]], list[dict[str, Any]]]:
    """Compatibility wrapper for callers that do not yet consume coverage metadata."""

    result = run_docling_detailed(
        input_pdf,
        extractor_dir,
        output_root,
        figures_dir,
        tables_dir,
        enabled=enabled,
        required=required,
        source_page_count=source_page_count,
    )
    return result.status, result.figures, result.tables
