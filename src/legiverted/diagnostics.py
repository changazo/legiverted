from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

import orjson

from legiverted.exceptions import InputError, ProcessingError

JSONObject = dict[str, Any]

SUPPORTED_SCHEMA_VERSIONS = frozenset({"2.0", "3.0"})
QUALITY_FIELDS = (
    "structurally_valid",
    "extraction_complete",
    "semantic_order_reliable",
    "citation_ready",
)


def _read_json(path: Path, *, required: bool = False) -> JSONObject | None:
    if not path.is_file():
        if required:
            raise ProcessingError(f"Required diagnostic artifact is missing: {path.name}")
        return None
    try:
        value = orjson.loads(path.read_bytes())
    except (OSError, orjson.JSONDecodeError) as exc:
        raise ProcessingError(f"Cannot read JSON artifact {path.name}: {exc}") from exc
    if not isinstance(value, dict):
        raise ProcessingError(f"JSON artifact must contain an object: {path.name}")
    return value


def _read_jsonl(path: Path, *, required: bool = False) -> list[JSONObject]:
    if not path.is_file():
        if required:
            raise ProcessingError(f"Required diagnostic artifact is missing: {path.name}")
        return []
    records: list[JSONObject] = []
    try:
        with path.open("rb") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    value = orjson.loads(line)
                except orjson.JSONDecodeError as exc:
                    raise ProcessingError(
                        f"Cannot read JSONL artifact {path.name} at line {line_number}: {exc}"
                    ) from exc
                if not isinstance(value, dict):
                    raise ProcessingError(
                        f"JSONL artifact {path.name} line {line_number} must contain an object."
                    )
                records.append(value)
    except OSError as exc:
        raise ProcessingError(f"Cannot read JSONL artifact {path.name}: {exc}") from exc
    return records


def _load_output(output_dir: Path) -> tuple[Path, JSONObject, str]:
    candidate = output_dir.expanduser()
    if not candidate.exists():
        raise InputError(f"Legiverted output directory does not exist: {output_dir}")
    if not candidate.is_dir():
        raise InputError(f"Legiverted output path is not a directory: {output_dir}")
    root = candidate.resolve()
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        raise InputError(f"Directory is not a Legiverted output: missing {manifest_path.name}")
    manifest = _read_json(manifest_path, required=True)
    assert manifest is not None
    schema_version = manifest.get("schema_version")
    if not isinstance(schema_version, str) or schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        supported = ", ".join(sorted(SUPPORTED_SCHEMA_VERSIONS))
        raise InputError(
            f"Unsupported or missing output schema_version {schema_version!r}; expected {supported}."
        )
    return root, manifest, schema_version


def _page_count(manifest: JSONObject) -> int:
    value = manifest.get("page_count")
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ProcessingError("manifest.json has no valid positive page_count.")
    return value


def _validate_page(page_number: int, page_count: int) -> None:
    if page_number < 1 or page_number > page_count:
        raise InputError(
            f"Physical page {page_number} is outside the available range 1-{page_count}."
        )


def _record_page_number(record: JSONObject) -> int | None:
    for key in ("page_number", "physical_page_number", "anchor_page_number"):
        value = record.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


def _records_for_page(records: Iterable[JSONObject], page_number: int) -> list[JSONObject]:
    selected: list[JSONObject] = []
    for record in records:
        if _record_page_number(record) == page_number:
            selected.append(record)
            continue
        pages = record.get("page_numbers")
        if isinstance(pages, list) and page_number in pages:
            selected.append(record)
    return selected


def _quality(value: JSONObject | None) -> JSONObject | None:
    if value is None:
        return None
    nested = value.get("quality")
    if isinstance(nested, dict):
        return dict(nested)
    selected = {field: value[field] for field in QUALITY_FIELDS if field in value}
    return selected or None


def _page_quality(root: Path, page: JSONObject, page_number: int) -> JSONObject | None:
    embedded = _quality(page)
    if embedded is not None:
        return embedded
    candidates = (
        root / "structured" / "page_quality.jsonl",
        root / "qa" / "page_quality.jsonl",
        root / "qa" / "quality_assessments.jsonl",
    )
    for path in candidates:
        if not path.is_file():
            continue
        matches = [
            record
            for record in _records_for_page(_read_jsonl(path), page_number)
            if record.get("scope") is None or record.get("scope") == "page"
        ]
        if matches:
            return _quality(matches[0]) or matches[0]
    return None


def _semantic_diagnostics(root: Path, page_number: int) -> JSONObject | None:
    report = _read_json(root / "structured" / "semantic_order.json")
    if report is None:
        return None
    pages = report.get("pages")
    if not isinstance(pages, list):
        raise ProcessingError("semantic_order.json has no valid pages array.")
    for value in pages:
        if isinstance(value, dict) and _record_page_number(value) == page_number:
            return value
    return None


def _optional_page_records(
    root: Path, relative_paths: tuple[str, ...], page: int
) -> list[JSONObject]:
    for relative_path in relative_paths:
        path = root / relative_path
        if path.is_file():
            return _records_for_page(_read_jsonl(path), page)
    return []


def _notes_for_page(root: Path, page_number: int) -> list[JSONObject]:
    records = _optional_page_records(
        root,
        ("structured/notes.jsonl", "structured/footnotes.jsonl"),
        page_number,
    )
    if records:
        return records
    for relative_path in ("structured/notes.jsonl", "structured/footnotes.jsonl"):
        path = root / relative_path
        if not path.is_file():
            continue
        page_prefix = f"P{page_number:04d}-"
        return [
            record
            for record in _read_jsonl(path)
            if str(record.get("anchor_semantic_block_id", "")).startswith(page_prefix)
            or any(
                str(block_id).startswith(page_prefix)
                for block_id in record.get("evidence_block_ids", [])
            )
        ]
    return []


def _page_issues(root: Path, page_number: int) -> list[JSONObject]:
    report = _read_json(root / "qa" / "qa_report.json")
    if report is None:
        return []
    issues = report.get("issues", [])
    if not isinstance(issues, list) or not all(isinstance(issue, dict) for issue in issues):
        raise ProcessingError("qa_report.json has no valid issues array.")
    return [issue for issue in issues if _record_page_number(issue) == page_number]


def inspect_output_page(output_dir: Path, page_number: int) -> JSONObject:
    """Read a single physical page's diagnostic records without modifying output files."""

    root, manifest, schema_version = _load_output(output_dir)
    page_count = _page_count(manifest)
    _validate_page(page_number, page_count)

    pages_path = root / "structured" / "pages.jsonl"
    pages = _read_jsonl(pages_path, required=True)
    matching_pages = _records_for_page(pages, page_number)
    if len(matching_pages) != 1:
        raise ProcessingError(
            f"Expected exactly one page record for physical page {page_number}, "
            f"found {len(matching_pages)}."
        )
    page_record = matching_pages[0]
    page_metadata = dict(page_record)
    evidence_blocks = page_metadata.pop("blocks", [])
    if not isinstance(evidence_blocks, list):
        raise ProcessingError(f"Page {page_number} has an invalid blocks collection.")

    semantic_blocks = _records_for_page(
        _read_jsonl(root / "structured" / "semantic_blocks.jsonl"), page_number
    )
    chunks = _records_for_page(_read_jsonl(root / "chunks" / "chunks_page_safe.jsonl"), page_number)
    ocr_regions = _records_for_page(
        _read_jsonl(root / "structured" / "ocr_regions.jsonl"), page_number
    )
    semantic_mappings = _records_for_page(
        _read_jsonl(root / "structured" / "semantic_mappings.jsonl"), page_number
    )
    order_diagnostics = _records_for_page(
        _read_jsonl(root / "structured" / "order_diagnostics.jsonl"), page_number
    )
    paragraph_assemblies = _records_for_page(
        _read_jsonl(root / "structured" / "paragraph_assemblies.jsonl"), page_number
    )
    figures = _optional_page_records(
        root,
        (
            "structured/canonical_figures.jsonl",
            "structured/figures.jsonl",
        ),
        page_number,
    )
    tables = _optional_page_records(
        root,
        (
            "structured/canonical_tables.jsonl",
            "structured/tables.jsonl",
        ),
        page_number,
    )
    notes = _notes_for_page(root, page_number)
    vector_visuals = _records_for_page(
        _read_jsonl(root / "structured" / "vector_visuals.jsonl"), page_number
    )
    picture_classifications = _records_for_page(
        _read_jsonl(root / "structured" / "picture_classifications.jsonl"), page_number
    )

    return {
        "ok": True,
        "exit_code": 0,
        "command": "inspect-page",
        "schema_version": schema_version,
        "document_id": manifest.get("document_id"),
        "output_dir": str(root),
        "page_number": page_number,
        "page_count": page_count,
        "page": page_metadata,
        "quality": _page_quality(root, page_record, page_number),
        "evidence_blocks": evidence_blocks,
        "semantic_blocks": semantic_blocks,
        "semantic_diagnostics": _semantic_diagnostics(root, page_number),
        "semantic_mappings": semantic_mappings,
        "order_diagnostics": order_diagnostics,
        "paragraph_assemblies": paragraph_assemblies,
        "chunks": chunks,
        "ocr_regions": ocr_regions,
        "figures": figures,
        "vector_visuals": vector_visuals,
        "tables": tables,
        "picture_classifications": picture_classifications,
        "notes": notes,
        "qa_issues": _page_issues(root, page_number),
    }


def inspect_existing_qa(output_dir: Path, page_number: int | None = None) -> JSONObject:
    """Read and optionally page-filter an existing QA report without rerunning QA."""

    root, manifest, schema_version = _load_output(output_dir)
    page_count = _page_count(manifest)
    if page_number is not None:
        _validate_page(page_number, page_count)

    report = _read_json(root / "qa" / "qa_report.json", required=True)
    assert report is not None
    report_schema = report.get("schema_version")
    if report_schema is not None and report_schema != schema_version:
        raise ProcessingError(
            "qa_report.json schema_version does not match manifest.json: "
            f"{report_schema!r} != {schema_version!r}."
        )
    raw_issues = report.get("issues", [])
    if not isinstance(raw_issues, list) or not all(isinstance(issue, dict) for issue in raw_issues):
        raise ProcessingError("qa_report.json has no valid issues array.")
    issues = list(raw_issues)
    if page_number is not None:
        issues = [issue for issue in issues if _record_page_number(issue) == page_number]

    page_quality: JSONObject | None = None
    if page_number is not None:
        page_records = _records_for_page(
            _read_jsonl(root / "structured" / "pages.jsonl"), page_number
        )
        if page_records:
            page_quality = _page_quality(root, page_records[0], page_number)

    return {
        "ok": True,
        "exit_code": 0,
        "command": "qa",
        "schema_version": schema_version,
        "document_id": manifest.get("document_id"),
        "output_dir": str(root),
        "page_number": page_number,
        "page_count": page_count,
        "document_ok": report.get("ok"),
        "status": report.get("status"),
        "document_quality": _quality(report) or _quality(manifest),
        "page_quality": page_quality,
        "error_count": sum(issue.get("severity") == "error" for issue in issues),
        "warning_count": sum(issue.get("severity") == "warning" for issue in issues),
        "issue_count": len(issues),
        "issues": issues,
        "document_error_count": report.get("error_count"),
        "document_warning_count": report.get("warning_count"),
    }
