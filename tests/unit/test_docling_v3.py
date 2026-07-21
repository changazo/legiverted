from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pymupdf
import pytest

from legiverted.extract import docling_extractor


def _make_pdf(path: Path, page_count: int) -> None:
    document = pymupdf.open()
    for page_number in range(1, page_count + 1):
        page = document.new_page(width=612, height=792)
        page.insert_text((72, 100), f"Synthetic Docling page {page_number}", fontsize=12)
    document.save(path)
    document.close()


def _fake_components(
    calls: list[tuple[int, int]],
    statuses: dict[tuple[int, int], str] | None = None,
) -> tuple[type[Any], type[Any], type[Any], type[Any], type[Any]]:
    status_by_range = statuses or {}

    class FakeInputFormat:
        PDF = "pdf"

    class FakePipelineOptions:
        def __init__(self) -> None:
            self.accelerator_options = SimpleNamespace(num_threads=4)
            self.picture_classification_options = SimpleNamespace(
                engine_options=SimpleNamespace(
                    engine_type="transformers",
                    top_k=None,
                    compile_model=True,
                ),
                model_spec=SimpleNamespace(
                    name="fixture-classifier",
                    repo_id="local/fixture-classifier",
                    revision="fixture-revision",
                ),
            )

        def __setattr__(self, name: str, value: Any) -> None:
            if name == "generate_table_images":
                raise AssertionError("deprecated generate_table_images API was used")
            object.__setattr__(self, name, value)

    class FakePdfFormatOption:
        def __init__(self, *, pipeline_options: Any, pipeline_cls: type[Any]) -> None:
            self.pipeline_options = pipeline_options
            self.pipeline_cls = pipeline_cls

    class FakeLegivertedPdfPipeline:
        pass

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

    class FakeConverter:
        def __init__(self, *, format_options: dict[str, Any]) -> None:
            self.format_options = format_options

        def convert(self, _source: Path, **kwargs: Any) -> Any:
            page_range = tuple(int(value) for value in kwargs["page_range"])
            assert len(page_range) == 2
            start, end = page_range
            calls.append((start, end))
            return SimpleNamespace(
                status=SimpleNamespace(value=status_by_range.get((start, end), "success")),
                document=FakeDocument(list(range(start, end + 1))),
                errors=[],
            )

    return (
        FakeInputFormat,
        FakePipelineOptions,
        FakeConverter,
        FakePdfFormatOption,
        FakeLegivertedPdfPipeline,
    )


def _install_fake(
    monkeypatch: pytest.MonkeyPatch,
    calls: list[tuple[int, int]],
    statuses: dict[tuple[int, int], str] | None = None,
) -> None:
    components = _fake_components(calls, statuses)
    monkeypatch.setattr(docling_extractor, "docling_available", lambda: True)
    monkeypatch.setattr(docling_extractor, "_load_docling_components", lambda: components)
    monkeypatch.setattr(
        "legiverted.extract.docling_extractor.importlib.metadata.version",
        lambda _name: "3.test",
    )


def _run(
    source: Path,
    root: Path,
    *,
    page_batch_size: int,
    cache_enabled: bool,
    cache_dir: Path,
) -> docling_extractor.DoclingRunResult:
    return docling_extractor.run_docling_detailed(
        source,
        root / "extractor",
        root,
        root / "figures",
        root / "tables",
        enabled=True,
        required=False,
        page_batch_size=page_batch_size,
        cache_enabled=cache_enabled,
        cache_dir=cache_dir,
    )


def test_reliable_pages_follow_successful_batches_and_deprecated_option_is_unused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "seven-pages.pdf"
    _make_pdf(source, 7)
    calls: list[tuple[int, int]] = []
    _install_fake(monkeypatch, calls, {(4, 6): "partial_success"})

    result = _run(
        source,
        tmp_path / "run",
        page_batch_size=3,
        cache_enabled=False,
        cache_dir=tmp_path / "cache",
    )

    assert calls == [(1, 3), (4, 6), (7, 7)]
    assert result.coverage is not None
    assert result.coverage["pages_seen"] == list(range(1, 8))
    assert result.coverage["page_coverage_complete"] is True
    assert result.coverage["conversion_status"] == "partial_success"
    assert result.coverage["complete"] is False
    assert result.coverage["reliable_pages"] == [1, 2, 3, 7]
    assert result.coverage["unreliable_pages"] == [4, 5, 6]
    pipeline_configuration = result.coverage["configuration"]["pipeline_options"]
    assert "generate_table_images" not in pipeline_configuration


def test_complete_docling_result_is_reused_from_deterministic_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "three-pages.pdf"
    _make_pdf(source, 3)
    calls: list[tuple[int, int]] = []
    _install_fake(monkeypatch, calls)
    cache_dir = tmp_path / "cache"

    first = _run(
        source,
        tmp_path / "first",
        page_batch_size=2,
        cache_enabled=True,
        cache_dir=cache_dir,
    )
    first_call_count = len(calls)
    second = _run(
        source,
        tmp_path / "second",
        page_batch_size=2,
        cache_enabled=True,
        cache_dir=cache_dir,
    )

    assert first_call_count == 2
    assert calls == [(1, 2), (3, 3)]
    assert first.coverage is not None and second.coverage is not None
    assert first.coverage["cache_hit"] is False
    assert second.coverage["cache_hit"] is True
    assert first.coverage["cache_key"] == second.coverage["cache_key"]
    assert second.coverage["complete"] is True
    assert second.coverage["reliable_pages"] == [1, 2, 3]
    assert (tmp_path / "second" / "extractor" / "document.json").is_file()
    assert (tmp_path / "second" / "extractor" / "document.md").is_file()
    assert len(list(cache_dir.glob("*/coverage.json"))) == 1
