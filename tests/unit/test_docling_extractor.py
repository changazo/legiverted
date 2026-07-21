from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import orjson
import pymupdf
import pytest

from legiverted.exceptions import DependencyUnavailableError, ProcessingError
from legiverted.extract import docling_extractor


def _make_pdf(path: Path, page_count: int) -> None:
    document = pymupdf.open()
    for page_number in range(1, page_count + 1):
        page = document.new_page(width=612, height=792)
        page.insert_text(
            (72, 100),
            f"Generated provenance fixture page {page_number}",
            fontsize=12,
        )
    document.save(path)
    document.close()


def _fake_docling_components(
    pages_seen: list[int],
    calls: list[dict[str, Any]],
    *,
    conversion_status: str = "success",
) -> tuple[type[Any], type[Any], type[Any], type[Any]]:
    class FakeInputFormat:
        PDF = "pdf"

    class FakePipelineOptions:
        do_ocr = True
        do_table_structure = True
        enable_remote_services = False
        allow_external_plugins = False

        def __init__(self) -> None:
            self.accelerator_options = SimpleNamespace(num_threads=4)

    class FakePdfFormatOption:
        def __init__(self, *, pipeline_options: Any) -> None:
            self.pipeline_options = pipeline_options

    class FakeDocument:
        def __init__(self, represented_pages: list[int]) -> None:
            self.represented_pages = represented_pages
            self.pages = {
                page_number: {"page_no": page_number} for page_number in represented_pages
            }

        @classmethod
        def concatenate(cls, documents: list[FakeDocument]) -> FakeDocument:
            concatenated_pages: list[int] = []
            current_max_page = 0
            for document in documents:
                if not document.represented_pages:
                    continue
                page_delta = current_max_page - min(document.represented_pages) + 1
                batch_pages = [
                    page_number + page_delta for page_number in document.represented_pages
                ]
                concatenated_pages.extend(batch_pages)
                current_max_page = max(batch_pages)
            return cls(concatenated_pages)

        def export_to_dict(self) -> dict[str, Any]:
            return {
                "pages": {str(page_number): record for page_number, record in self.pages.items()},
                "texts": [
                    {
                        "label": "text",
                        "text": f"Page {page_number}",
                        "prov": [{"page_no": page_number}],
                    }
                    for page_number in self.represented_pages
                ],
            }

        def export_to_markdown(self) -> str:
            return "\n".join(f"Page {page_number}" for page_number in self.represented_pages)

    class FakeDocumentConverter:
        def __init__(self, *, format_options: dict[str, Any]) -> None:
            self.format_options = format_options

        def convert(self, source: Path, **kwargs: Any) -> Any:
            calls.append(
                {"source": source, "kwargs": kwargs, "format_options": self.format_options}
            )
            start, end = kwargs["page_range"]
            represented_pages = [
                page_number for page_number in pages_seen if start <= page_number <= end
            ]
            return SimpleNamespace(
                status=SimpleNamespace(value=conversion_status),
                document=FakeDocument(represented_pages),
                errors=[],
            )

    return FakeInputFormat, FakePipelineOptions, FakeDocumentConverter, FakePdfFormatOption


def _run_with_fake_docling(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    pages_seen: list[int],
    required: bool,
    conversion_status: str = "success",
) -> tuple[docling_extractor.DoclingRunResult, list[dict[str, Any]]]:
    source = tmp_path / "long.pdf"
    _make_pdf(source, 17)
    calls: list[dict[str, Any]] = []
    components = _fake_docling_components(
        pages_seen,
        calls,
        conversion_status=conversion_status,
    )
    monkeypatch.setattr(docling_extractor, "docling_available", lambda: True)
    monkeypatch.setattr(docling_extractor, "_load_docling_components", lambda: components)
    monkeypatch.setattr(docling_extractor.importlib.metadata, "version", lambda _name: "2.113.0")

    result = docling_extractor.run_docling_detailed(
        source,
        tmp_path / "extractor",
        tmp_path,
        tmp_path / "figures",
        tmp_path / "tables",
        enabled=True,
        required=required,
    )
    return result, calls


def test_long_pdf_explicitly_requests_every_physical_page(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    result, calls = _run_with_fake_docling(
        monkeypatch,
        tmp_path,
        pages_seen=list(range(1, 18)),
        required=True,
    )

    assert len(calls) == 17
    assert [call["kwargs"]["page_range"] for call in calls] == [
        (page_number, page_number) for page_number in range(1, 18)
    ]
    assert all(call["kwargs"]["raises_on_error"] is True for call in calls)
    assert all(call["kwargs"]["max_num_pages"] == 17 for call in calls)
    assert result.status.executed
    assert result.coverage is not None
    assert result.coverage["requested_range"] == [1, 17]
    assert result.coverage["pages_seen"] == list(range(1, 18))
    assert result.coverage["missing_pages"] == []
    assert result.coverage["coverage_ratio"] == 1.0
    assert result.coverage["complete"] is True
    assert result.coverage["configuration"]["conversion"]["requested_batches"] == [
        [page_number, page_number] for page_number in range(1, 18)
    ]

    persisted = orjson.loads((tmp_path / "extractor" / "coverage.json").read_bytes())
    assert persisted == result.coverage


def test_incomplete_optional_docling_warns_and_returns_partial_artifacts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    result, _calls = _run_with_fake_docling(
        monkeypatch,
        tmp_path,
        pages_seen=list(range(1, 11)),
        required=False,
    )

    assert result.status.executed
    assert result.status.detail is not None
    assert result.status.detail.startswith("DOCLING_PAGE_COVERAGE_MISMATCH")
    assert result.coverage is not None
    assert result.coverage["missing_pages"] == list(range(11, 18))
    assert result.coverage["coverage_ratio"] == pytest.approx(10 / 17)
    assert (tmp_path / "extractor" / "document.json").exists()


def test_incomplete_required_docling_fails_after_persisting_coverage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "long.pdf"
    _make_pdf(source, 17)
    calls: list[dict[str, Any]] = []
    components = _fake_docling_components(list(range(1, 11)), calls)
    monkeypatch.setattr(docling_extractor, "docling_available", lambda: True)
    monkeypatch.setattr(docling_extractor, "_load_docling_components", lambda: components)
    monkeypatch.setattr(docling_extractor.importlib.metadata, "version", lambda _name: "2.113.0")

    with pytest.raises(ProcessingError, match="DOCLING_PAGE_COVERAGE_MISMATCH"):
        docling_extractor.run_docling_detailed(
            source,
            tmp_path / "extractor",
            tmp_path,
            tmp_path / "figures",
            tmp_path / "tables",
            enabled=True,
            required=True,
        )

    persisted = orjson.loads((tmp_path / "extractor" / "coverage.json").read_bytes())
    assert persisted["complete"] is False
    assert persisted["missing_pages"] == list(range(11, 18))


def test_batched_merge_does_not_renumber_pages_after_a_missing_page(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    represented_pages = [page_number for page_number in range(1, 18) if page_number != 6]
    result, _calls = _run_with_fake_docling(
        monkeypatch,
        tmp_path,
        pages_seen=represented_pages,
        required=False,
    )

    assert result.coverage is not None
    assert result.coverage["pages_seen"] == represented_pages
    assert result.coverage["missing_pages"] == [6]
    persisted_document = orjson.loads((tmp_path / "extractor" / "document.json").read_bytes())
    assert (
        sorted(int(page_number) for page_number in persisted_document["pages"]) == represented_pages
    )


def test_required_docling_rejects_partial_status_even_with_full_page_provenance(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with pytest.raises(ProcessingError, match="did not report success"):
        _run_with_fake_docling(
            monkeypatch,
            tmp_path,
            pages_seen=list(range(1, 18)),
            required=True,
            conversion_status="partial_success",
        )

    persisted = orjson.loads((tmp_path / "extractor" / "coverage.json").read_bytes())
    assert persisted["page_coverage_complete"] is True
    assert persisted["complete"] is False
    assert persisted["conversion_status"] == "partial_success"


def test_optional_unavailable_docling_persists_zero_coverage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "three-pages.pdf"
    _make_pdf(source, 3)
    monkeypatch.setattr(docling_extractor, "docling_available", lambda: False)

    result = docling_extractor.run_docling_detailed(
        source,
        tmp_path / "extractor",
        tmp_path,
        tmp_path / "figures",
        tmp_path / "tables",
        enabled=True,
        required=False,
    )

    assert result.coverage is not None
    assert result.coverage["requested_range"] == [1, 3]
    assert result.coverage["pages_seen"] == []
    assert result.coverage["missing_pages"] == [1, 2, 3]
    assert result.coverage["coverage_ratio"] == 0.0
    assert result.coverage["conversion_status"] == "unavailable"
    persisted = orjson.loads((tmp_path / "extractor" / "coverage.json").read_bytes())
    assert persisted == result.coverage


@pytest.mark.parametrize("enabled", [True, False])
def test_required_docling_cannot_be_unavailable_or_disabled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, enabled: bool
) -> None:
    source = tmp_path / "required.pdf"
    _make_pdf(source, 2)
    monkeypatch.setattr(docling_extractor, "docling_available", lambda: False)

    with pytest.raises(DependencyUnavailableError, match="Docling is required"):
        docling_extractor.run_docling_detailed(
            source,
            tmp_path / "extractor",
            tmp_path,
            tmp_path / "figures",
            tmp_path / "tables",
            enabled=enabled,
            required=True,
        )

    if enabled:
        persisted = orjson.loads((tmp_path / "extractor" / "coverage.json").read_bytes())
        assert persisted["missing_pages"] == [1, 2]
