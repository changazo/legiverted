from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("docling")

from legiverted.extract import docling_pipeline


class _FakePictureClassifier:
    images_scale = 2.0

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs


def _options(*, classify_pictures: bool, images_scale: float = 2.0) -> SimpleNamespace:
    return SimpleNamespace(
        artifacts_path=None,
        enable_remote_services=False,
        allow_external_plugins=False,
        generate_page_images=False,
        generate_picture_images=False,
        do_formula_enrichment=False,
        do_code_enrichment=False,
        do_picture_description=False,
        do_chart_extraction=False,
        do_picture_classification=classify_pictures,
        picture_classification_options=object(),
        accelerator_options=object(),
        images_scale=images_scale,
    )


def test_restricted_pipeline_constructs_only_requested_picture_classifier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(docling_pipeline, "DocumentPictureClassifier", _FakePictureClassifier)
    monkeypatch.setattr(docling_pipeline.LegivertedPdfPipeline, "_init_models", lambda _self: None)

    pipeline = docling_pipeline.LegivertedPdfPipeline(
        _options(classify_pictures=True, images_scale=2.5)
    )

    assert len(pipeline.enrichment_pipe) == 1
    classifier = pipeline.enrichment_pipe[0]
    assert isinstance(classifier, _FakePictureClassifier)
    assert classifier.images_scale == pytest.approx(2.5)
    assert classifier.kwargs["enabled"] is True
    assert classifier.kwargs["enable_remote_services"] is False


def test_restricted_pipeline_constructs_no_enrichment_when_classifier_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected_classifier(**_kwargs: Any) -> None:
        raise AssertionError("disabled classifier must not be constructed")

    monkeypatch.setattr(docling_pipeline, "DocumentPictureClassifier", unexpected_classifier)
    monkeypatch.setattr(docling_pipeline.LegivertedPdfPipeline, "_init_models", lambda _self: None)

    pipeline = docling_pipeline.LegivertedPdfPipeline(_options(classify_pictures=False))

    assert pipeline.enrichment_pipe == []


@pytest.mark.parametrize(
    "option",
    [
        "enable_remote_services",
        "allow_external_plugins",
        "generate_page_images",
        "generate_picture_images",
        "do_formula_enrichment",
        "do_code_enrichment",
        "do_picture_description",
        "do_chart_extraction",
    ],
)
def test_restricted_pipeline_fails_closed_for_disallowed_options(
    option: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(docling_pipeline.LegivertedPdfPipeline, "_init_models", lambda _self: None)
    pipeline_options = _options(classify_pictures=False)
    setattr(pipeline_options, option, True)

    with pytest.raises(ValueError, match=option):
        docling_pipeline.LegivertedPdfPipeline(pipeline_options)
