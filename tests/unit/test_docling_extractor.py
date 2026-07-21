from __future__ import annotations

from copy import deepcopy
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
    enrichment_items: dict[str, list[dict[str, Any]]] | None = None,
) -> tuple[type[Any], type[Any], type[Any], type[Any], type[Any]]:
    class FakeInputFormat:
        PDF = "pdf"

    class FakePipelineOptions:
        do_ocr = True
        do_table_structure = True
        enable_remote_services = False
        allow_external_plugins = False

        def __init__(self) -> None:
            self.accelerator_options = SimpleNamespace(num_threads=4)
            self.do_picture_description = True
            self.do_chart_extraction = True
            picture_spec = SimpleNamespace(
                name="document_figure_classifier_v2",
                repo_id="local/picture-classifier",
                revision="fixture-picture-revision",
                get_repo_id=lambda _engine: "local/picture-classifier",
                get_revision=lambda _engine: picture_spec.revision,
            )
            self.picture_classification_options = SimpleNamespace(
                engine_options=SimpleNamespace(engine_type="transformers", top_k=None),
                model_spec=picture_spec,
            )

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
            payload: dict[str, Any] = {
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
            for collection, items in (enrichment_items or {}).items():
                payload.setdefault(collection, []).extend(deepcopy(items))
            return payload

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

    return (
        FakeInputFormat,
        FakePipelineOptions,
        FakeDocumentConverter,
        FakePdfFormatOption,
        FakeLegivertedPdfPipeline,
    )


def _run_with_fake_docling(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    pages_seen: list[int],
    required: bool,
    conversion_status: str = "success",
    enrichment_items: dict[str, list[dict[str, Any]]] | None = None,
    classify_pictures: bool = False,
    picture_images_scale: float = 2.0,
    cache_enabled: bool = True,
    cache_dir: Path | None = None,
) -> tuple[docling_extractor.DoclingRunResult, list[dict[str, Any]]]:
    source = tmp_path / "long.pdf"
    _make_pdf(source, 17)
    calls: list[dict[str, Any]] = []
    components = _fake_docling_components(
        pages_seen,
        calls,
        conversion_status=conversion_status,
        enrichment_items=enrichment_items,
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
        classify_pictures=classify_pictures,
        picture_images_scale=picture_images_scale,
        cache_enabled=cache_enabled,
        cache_dir=cache_dir,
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


def test_disabled_docling_records_configured_classifier_as_unavailable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "disabled-classifier.pdf"
    _make_pdf(source, 2)
    monkeypatch.setattr(docling_extractor, "docling_available", lambda: True)
    monkeypatch.setattr(docling_extractor.importlib.metadata, "version", lambda _name: "2.113.0")

    result = docling_extractor.run_docling_detailed(
        source,
        tmp_path / "extractor",
        tmp_path,
        tmp_path / "figures",
        tmp_path / "tables",
        enabled=False,
        required=False,
        classify_pictures=True,
    )

    assert result.coverage is not None
    assert result.coverage["conversion_status"] == "disabled"
    assert result.coverage["enrichments_complete"] is False
    stage = result.coverage["enrichment_status"]["stages"]["picture_classification"]
    assert stage["requested"] is True
    assert stage["status"] == "unavailable"
    assert result.coverage["configuration"]["availability"]["enabled"] is False


def test_failed_conversion_cannot_report_classifier_not_applicable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    result, _calls = _run_with_fake_docling(
        monkeypatch,
        tmp_path,
        pages_seen=[],
        required=False,
        conversion_status="failure",
        classify_pictures=True,
        cache_enabled=False,
    )

    assert result.coverage is not None
    stage = result.coverage["enrichment_status"]["stages"]["picture_classification"]
    assert stage["status"] == "failed"
    assert stage["evaluation_complete"] is False
    assert result.coverage["enrichments_complete"] is False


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


def test_requested_picture_classification_maps_to_exact_local_docling_options(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    result, calls = _run_with_fake_docling(
        monkeypatch,
        tmp_path,
        pages_seen=list(range(1, 18)),
        required=False,
        classify_pictures=True,
        picture_images_scale=2.5,
        cache_enabled=False,
    )

    format_option = calls[0]["format_options"]["pdf"]
    pipeline_options = format_option.pipeline_options
    assert format_option.pipeline_cls.__name__ == "FakeLegivertedPdfPipeline"
    assert pipeline_options.do_formula_enrichment is False
    assert pipeline_options.do_code_enrichment is False
    assert pipeline_options.do_picture_description is False
    assert pipeline_options.do_chart_extraction is False
    assert pipeline_options.do_picture_classification is True
    assert pipeline_options.generate_picture_images is False
    assert pipeline_options.images_scale == pytest.approx(2.5)
    assert pipeline_options.picture_classification_options.engine_options.compile_model is False
    assert pipeline_options.picture_classification_options._keep_deprecated_annotations is False
    assert (
        pipeline_options.picture_classification_options.model_spec.revision
        == docling_extractor._PICTURE_CLASSIFIER_REVISION
    )
    assert pipeline_options.enable_remote_services is False
    assert pipeline_options.allow_external_plugins is False
    assert result.coverage is not None
    configuration = result.coverage["configuration"]
    assert configuration["pipeline_class"].endswith(".LegivertedPdfPipeline")
    assert configuration["pipeline_options"]["do_formula_enrichment"] is False
    assert configuration["pipeline_options"]["do_code_enrichment"] is False
    assert configuration["pipeline_options"]["do_picture_description"] is False
    assert configuration["pipeline_options"]["do_chart_extraction"] is False
    assert configuration["pipeline_options"]["do_picture_classification"] is True
    assert configuration["pipeline_options"]["generate_picture_images"] is False
    assert configuration["pipeline_options"]["requested_picture_images_scale"] == pytest.approx(2.5)
    assert configuration["pipeline_options"]["images_scale"] == pytest.approx(2.5)
    assert configuration["pipeline_options"]["enrichment_stage_policy"] == [
        "document_picture_classifier"
    ]
    assert set(configuration["enrichment_models"]) == {"picture_classification"}
    assert configuration["enrichment_models"]["picture_classification"] == {
        "name": "document_figure_classifier_v2",
        "repo_id": "local/picture-classifier",
        "revision": docling_extractor._PICTURE_CLASSIFIER_REVISION,
        "engine_type": "transformers",
        "top_k": None,
        "compile_model": False,
        "enabled": True,
        "crop_images_scale": 2.5,
        "generate_picture_images": False,
        "keep_deprecated_annotations": False,
    }
    assert result.coverage["enrichments_complete"] is True
    assert {
        name: stage["status"]
        for name, stage in result.coverage["enrichment_status"]["stages"].items()
    } == {
        "picture_classification": "not_applicable",
    }


def test_pipeline_options_omit_all_forbidden_vlm_configuration() -> None:
    pytest.importorskip("docling")
    from docling.datamodel.pipeline_options import PdfPipelineOptions

    pipeline_options = docling_extractor._new_pipeline_options(PdfPipelineOptions)

    assert pipeline_options.code_formula_options is None
    assert pipeline_options.picture_description_options is None
    assert pipeline_options.chart_extraction_options is None
    assert pipeline_options.do_formula_enrichment is False
    assert pipeline_options.do_code_enrichment is False
    assert pipeline_options.do_picture_description is False
    assert pipeline_options.do_chart_extraction is False


def test_disabled_classifier_preserves_structural_scale_but_records_requested_scale(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    result, calls = _run_with_fake_docling(
        monkeypatch,
        tmp_path,
        pages_seen=list(range(1, 18)),
        required=False,
        classify_pictures=False,
        picture_images_scale=3.5,
        cache_enabled=False,
    )

    options = calls[0]["format_options"]["pdf"].pipeline_options
    assert options.images_scale == pytest.approx(1.0)
    assert result.coverage is not None
    resolved = result.coverage["configuration"]
    assert resolved["pipeline_options"]["requested_picture_images_scale"] == pytest.approx(3.5)
    assert resolved["pipeline_options"]["images_scale"] == pytest.approx(1.0)
    assert resolved["pipeline_options"]["enrichment_stage_policy"] == []
    assert resolved["enrichment_models"]["picture_classification"]["enabled"] is False
    assert resolved["enrichment_models"]["picture_classification"]["crop_images_scale"] is None


def test_enrichment_audit_reads_new_and_legacy_picture_metadata() -> None:
    audit = docling_extractor._audit_docling_enrichments(
        {
            "pictures": [
                {
                    "self_ref": "#/pictures/0",
                    "meta": {
                        "classification": {
                            "predictions": [
                                {
                                    "class_name": "diagram",
                                    "confidence": 0.91,
                                    "created_by": "DocumentPictureClassifier",
                                }
                            ]
                        }
                    },
                },
                {
                    "self_ref": "#/pictures/1",
                    "annotations": [
                        {
                            "kind": "classification",
                            "predicted_classes": [{"class_name": "logo", "confidence": 0.88}],
                        }
                    ],
                },
                {"self_ref": "#/pictures/2"},
            ],
        },
        classify_pictures=True,
    )

    assert audit["complete"] is False
    assert audit["stages"]["picture_classification"]["completed_count"] == 2
    assert audit["stages"]["picture_classification"]["unresolved_source_element_ids"] == [
        "#/pictures/2"
    ]

    rows = docling_extractor._picture_classification_rows(
        {
            "meta": {
                "classification": {
                    "predictions": [
                        {
                            "class_name": "diagram",
                            "confidence": 0.91,
                            "created_by": "DocumentPictureClassifier",
                        }
                    ]
                }
            },
            "annotations": [
                {
                    "kind": "classification",
                    "provenance": "legacy-classifier-name",
                    "predicted_classes": [
                        {"class_name": "Diagram", "confidence": 0.91},
                        {"class_name": "logo", "confidence": 0.72},
                    ],
                }
            ],
        }
    )
    assert rows == [
        {
            "classification_label": "diagram",
            "confidence": 0.91,
            "classifier_id": "DocumentPictureClassifier",
        }
    ]


def test_materialized_picture_asset_retains_normalized_classifications(
    tmp_path: Path,
) -> None:
    source = tmp_path / "classified-picture.pdf"
    _make_pdf(source, 1)
    figures = tmp_path / "figures"
    tables = tmp_path / "tables"
    figures.mkdir()
    tables.mkdir()
    figure_rows, table_rows = docling_extractor._materialize_visual_items(
        {
            "pictures": [
                {
                    "self_ref": "#/pictures/0",
                    "label": "picture",
                    "prov": [
                        {
                            "page_no": 1,
                            "bbox": {
                                "l": 70,
                                "t": 700,
                                "r": 300,
                                "b": 500,
                                "coord_origin": "BOTTOMLEFT",
                            },
                        }
                    ],
                    "meta": {
                        "classification": {
                            "predictions": [
                                {
                                    "class_name": "logo",
                                    "confidence": 0.97,
                                    "created_by": "DocumentPictureClassifier",
                                }
                            ]
                        }
                    },
                }
            ]
        },
        source,
        tmp_path,
        figures,
        tables,
        classifier_id="local/picture-classifier@fixture-picture-revision",
    )

    assert table_rows == []
    assert figure_rows[0]["source_element_id"] == "#/pictures/0"
    assert figure_rows[0]["classification_provenance_resolved"] is True
    assert figure_rows[0]["docling_provenance"][0]["page_no"] == 1
    assert figure_rows[0]["picture_classifications"] == [
        {
            "classification_label": "logo",
            "confidence": 0.97,
            "classifier_id": "local/picture-classifier@fixture-picture-revision",
        }
    ]


def test_picture_classification_uses_resolved_model_id_when_prediction_omits_it() -> None:
    rows = docling_extractor._picture_classification_rows(
        {
            "self_ref": "#/pictures/7",
            "meta": {
                "classification": {"predictions": [{"class_name": "chart", "confidence": 0.83}]}
            },
        },
        classifier_id="local/picture-classifier@fixture-picture-revision",
    )

    assert rows == [
        {
            "classification_label": "chart",
            "confidence": 0.83,
            "classifier_id": "local/picture-classifier@fixture-picture-revision",
        }
    ]


def test_optional_enrichment_failure_is_degraded_and_not_cached(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cache_dir = tmp_path / "cache"
    result, _calls = _run_with_fake_docling(
        monkeypatch,
        tmp_path,
        pages_seen=list(range(1, 18)),
        required=False,
        enrichment_items={"pictures": [{"self_ref": "#/pictures/0", "label": "picture"}]},
        classify_pictures=True,
        cache_dir=cache_dir,
    )

    assert result.status.executed is True
    assert result.status.detail is not None
    assert result.status.detail.startswith("DOCLING_ENRICHMENT_FAILED")
    assert result.coverage is not None
    assert result.coverage["complete"] is True
    assert result.coverage["enrichments_complete"] is False
    assert not list(cache_dir.glob("*/coverage.json"))


def test_required_enrichment_failure_raises_after_persisting_audit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with pytest.raises(ProcessingError, match="DOCLING_ENRICHMENT_FAILED"):
        _run_with_fake_docling(
            monkeypatch,
            tmp_path,
            pages_seen=list(range(1, 18)),
            required=True,
            enrichment_items={"pictures": [{"self_ref": "#/pictures/0", "label": "picture"}]},
            classify_pictures=True,
            cache_enabled=False,
        )

    coverage = orjson.loads((tmp_path / "extractor" / "coverage.json").read_bytes())
    assert coverage["complete"] is True
    assert coverage["enrichments_complete"] is False
    assert coverage["enrichment_status"]["stages"]["picture_classification"]["status"] == "failed"


@pytest.mark.parametrize(
    "changed_configuration",
    [
        {"do_picture_classification": True},
        {"images_scale": 3.0},
        {"requested_picture_images_scale": 3.0},
    ],
)
def test_every_enrichment_option_invalidates_docling_cache_key(
    tmp_path: Path, changed_configuration: dict[str, object]
) -> None:
    source = tmp_path / "cache-key.pdf"
    _make_pdf(source, 1)
    base = {
        "pipeline_options": {
            "do_formula_enrichment": False,
            "do_code_enrichment": False,
            "do_picture_classification": False,
            "generate_picture_images": False,
            "requested_picture_images_scale": 2.0,
            "images_scale": 2.0,
        }
    }
    changed = deepcopy(base)
    changed["pipeline_options"].update(changed_configuration)

    assert docling_extractor._docling_cache_key(
        source, "2.113.0", base
    ) != docling_extractor._docling_cache_key(source, "2.113.0", changed)


def test_picture_classifier_revision_invalidates_docling_cache_key(tmp_path: Path) -> None:
    source = tmp_path / "classifier-cache-key.pdf"
    _make_pdf(source, 1)
    base = {
        "pipeline_options": {"do_picture_classification": True},
        "enrichment_models": {
            "picture_classification": {
                "repo_id": "local/picture-classifier",
                "revision": "revision-a",
            }
        },
    }
    changed = deepcopy(base)
    changed["enrichment_models"]["picture_classification"]["revision"] = "revision-b"

    assert docling_extractor._docling_cache_key(
        source, "2.113.0", base
    ) != docling_extractor._docling_cache_key(source, "2.113.0", changed)
