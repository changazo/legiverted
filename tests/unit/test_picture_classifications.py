from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from legiverted.models import PageRecord
from legiverted.reconcile.picture_classifications import (
    bbox_from_docling_provenance,
    build_picture_classification_layer,
)


def _page(page_number: int = 1) -> PageRecord:
    return PageRecord(
        page_index=page_number - 1,
        page_number=page_number,
        width=600,
        height=800,
        raw_text="",
        normalized_text="",
        character_count=0,
    )


def _picture(
    source_element_id: str,
    *,
    page_number: int = 1,
    bbox: Sequence[float] = (100, 700, 300, 500),
    predictions: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    left, top, right, bottom = bbox
    return {
        "self_ref": source_element_id,
        "prov": [
            {
                "page_no": page_number,
                "bbox": {"l": left, "t": top, "r": right, "b": bottom},
                "coord_origin": "BOTTOMLEFT",
                "charspan": [11, 29],
            }
        ],
        "meta": {"classification": {"predictions": list(predictions)}},
    }


def _asset(
    asset_id: str,
    source_element_id: str,
    *,
    page_number: int = 1,
    bbox: Sequence[float] = (100, 100, 300, 300),
    predictions: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    return {
        "item_id": asset_id,
        "source": "docling_provenance_crop",
        "label": "picture",
        "self_ref": source_element_id,
        "page_number": page_number,
        "bbox": list(bbox),
        "picture_classifications": list(predictions),
    }


def test_bottomleft_bbox_is_converted_to_physical_top_left_coordinates() -> None:
    bbox = bbox_from_docling_provenance(
        {
            "bbox": {"l": 100, "t": 700, "r": 300, "b": 500},
            "coord_origin": "BOTTOMLEFT",
        },
        page_height=800,
    )

    assert bbox is not None
    assert bbox.as_list() == [100.0, 100.0, 300.0, 300.0]


def test_import_links_docling_source_raw_asset_and_canonical_figure() -> None:
    predictions = [
        {
            "class_name": "chart",
            "confidence": 0.96,
            "created_by": "DocumentPictureClassifier-v2.5",
        }
    ]
    source_id = "#/pictures/7"
    document = {"pictures": [_picture(source_id, predictions=predictions)]}
    raw_asset = _asset("DOCLING-PICTURE-0001", source_id, predictions=predictions)
    figures = [
        {
            "canonical_figure_id": "FIG-P0001-001",
            "asset_ids": ["DOCLING-PICTURE-0001"],
        }
    ]

    result = build_picture_classification_layer(
        document,
        pages=[_page()],
        raw_visual_assets=[raw_asset],
        canonical_figures=figures,
    )

    assert result.counts == {
        "detected_pictures": 1,
        "classified_pictures": 1,
        "unresolved_picture_classifications": 0,
        "picture_classification_predictions": 1,
        "picture_classification_records": 1,
    }
    record = result.records[0]
    assert record.classification_id == "PICCLS-P0001-0001"
    assert record.bbox is not None
    assert record.bbox.as_list() == [100.0, 100.0, 300.0, 300.0]
    assert record.source_element_id == source_id
    assert record.source_provenance[0].coordinate_origin == "TOPLEFT_PHYSICAL"
    assert record.source_provenance[0].bbox == record.bbox
    assert record.source_provenance[0].docling_bbox is not None
    assert record.source_provenance[0].docling_bbox.as_list() == [
        100.0,
        700.0,
        300.0,
        500.0,
    ]
    assert record.source_provenance[0].docling_coordinate_origin == "BOTTOMLEFT"
    assert record.source_provenance[0].docling_charspan == (11, 29)
    assert record.raw_asset_id == "DOCLING-PICTURE-0001"
    assert record.raw_asset_link_method == "docling_self_ref"
    assert record.canonical_figure_id == "FIG-P0001-001"
    assert record.canonical_figure_link_method == "raw_asset_membership"
    assert record.link_confidence == 1.0
    assert record.provenance_resolved
    assert record.warnings == []
    assert result.issues == ()
    assert result.raw_asset_updates["DOCLING-PICTURE-0001"]["picture_classification_ids"] == [
        "PICCLS-P0001-0001"
    ]
    assert result.canonical_figure_updates["FIG-P0001-001"]["picture_classification_ids"] == [
        "PICCLS-P0001-0001"
    ]


def test_legacy_annotation_is_deduplicated_against_primary_metadata() -> None:
    picture = _picture(
        "#/pictures/2",
        predictions=[
            {
                "class_name": "diagram",
                "confidence": 0.91,
                "created_by": "primary-classifier",
            }
        ],
    )
    picture["annotations"] = [
        {
            "kind": "classification",
            "provenance": "legacy-classifier",
            "predicted_classes": [{"class_name": "diagram", "confidence": 0.91}],
        }
    ]

    result = build_picture_classification_layer(
        {"pictures": [picture]},
        pages=[_page()],
        raw_visual_assets=[_asset("A", "#/pictures/2")],
        canonical_figures=[],
    )

    assert result.prediction_count == 1
    assert [
        prediction.model_dump(mode="json")
        for prediction in result.records[0].picture_classifications
    ] == [
        {
            "classification_label": "diagram",
            "confidence": 0.91,
            "classifier_id": "primary-classifier",
        }
    ]


def test_raw_asset_only_metadata_is_imported_without_duplicate_promotion() -> None:
    predictions = [
        {
            "classification_label": "photograph",
            "confidence": 0.88,
            "classifier_id": "local-picture-classifier",
        }
    ]
    raw_asset = _asset(
        "RAW-ONLY",
        "#/pictures/raw-only",
        predictions=predictions,
    )

    result = build_picture_classification_layer(
        None,
        pages=[_page()],
        raw_visual_assets=[raw_asset],
        canonical_figures=[],
    )

    assert result.detected_picture_count == 1
    assert result.classified_picture_count == 1
    assert result.prediction_count == 1
    assert result.classified_record_count == 1
    record = result.records[0]
    assert record.source_element_id == "#/pictures/raw-only"
    assert record.raw_asset_id == "RAW-ONLY"
    assert record.canonical_figure_id is None
    assert record.canonical_figure_link_method == "not_linked"
    assert record.provenance_resolved
    assert result.issues == ()


def test_geometry_fallback_and_unresolved_links_are_explicit() -> None:
    document = {
        "pictures": [
            _picture(
                "#/pictures/geometry",
                predictions=[{"class_name": "diagram", "confidence": 0.87}],
            ),
            _picture(
                "#/pictures/unresolved",
                bbox=(350, 700, 520, 520),
                predictions=[{"class_name": "chart", "confidence": 0.82}],
            ),
        ]
    }
    raw_asset = _asset(
        "GEOMETRY-ASSET",
        "#/pictures/different",
        bbox=(102, 102, 298, 298),
    )

    result = build_picture_classification_layer(
        document,
        pages=[_page()],
        raw_visual_assets=[raw_asset],
        canonical_figures=[],
    )

    by_source = {record.source_element_id: record for record in result.records}
    geometry = by_source["#/pictures/geometry"]
    assert geometry.raw_asset_id == "GEOMETRY-ASSET"
    assert geometry.raw_asset_link_method == "geometry"
    assert geometry.provenance_resolved
    unresolved = by_source["#/pictures/unresolved"]
    assert unresolved.raw_asset_id is None
    assert unresolved.raw_asset_link_method == "unresolved"
    assert unresolved.unresolved_reason == "raw_visual_asset_not_found"
    assert not unresolved.provenance_resolved
    assert result.unresolved_picture_classification_count == 1
    assert "PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED" in unresolved.warnings


def test_reused_raw_asset_links_to_canonical_figure_on_classified_page() -> None:
    source_id = "#/pictures/page-two"
    result = build_picture_classification_layer(
        {
            "pictures": [
                _picture(
                    source_id,
                    page_number=2,
                    predictions=[{"class_name": "diagram", "confidence": 0.9}],
                )
            ]
        },
        pages=[_page(1), _page(2)],
        raw_visual_assets=[
            _asset(
                "SHARED-ASSET",
                "#/pictures/different",
                page_number=2,
                bbox=(100, 100, 300, 300),
            )
        ],
        canonical_figures=[
            {
                "canonical_figure_id": "FIG-P0001-001",
                "page_number": 1,
                "asset_ids": ["SHARED-ASSET"],
            },
            {
                "canonical_figure_id": "FIG-P0002-001",
                "page_number": 2,
                "asset_ids": ["SHARED-ASSET"],
            },
        ],
    )

    record = result.records[0]
    assert record.page_number == 2
    assert record.raw_asset_link_method == "geometry"
    assert record.canonical_figure_id == "FIG-P0002-001"
    assert record.canonical_figure_link_method == "raw_asset_membership"
    assert "PICTURE_CLASSIFICATION_CONFLICT" not in record.warnings


def test_source_picture_and_page_local_record_counts_remain_distinct() -> None:
    picture = _picture(
        "#/pictures/multipage",
        predictions=[{"class_name": "diagram", "confidence": 0.9}],
    )
    picture["prov"].append(
        {
            "page_no": 2,
            "bbox": {"l": 100, "t": 700, "r": 300, "b": 500},
            "coord_origin": "BOTTOMLEFT",
        }
    )
    raw_asset = {
        "item_id": "MULTIPAGE-ASSET",
        "source": "docling_provenance_crop",
        "label": "picture",
        "source_element_id": "#/pictures/multipage",
        "page_numbers": [1, 2],
        "bboxes_by_page": {
            "1": [[100, 100, 300, 300]],
            "2": [[100, 100, 300, 300]],
        },
    }

    result = build_picture_classification_layer(
        {"pictures": [picture]},
        pages=[_page(1), _page(2)],
        raw_visual_assets=[raw_asset],
        canonical_figures=[],
    )

    assert result.detected_picture_count == 1
    assert result.classified_picture_count == 1
    assert result.classified_record_count == 2
    assert [record.page_number for record in result.records] == [1, 2]


def test_low_confidence_and_conflicting_predictions_emit_scoped_issues() -> None:
    source_id = "#/pictures/conflict"
    document = {
        "pictures": [
            _picture(
                source_id,
                predictions=[
                    {"class_name": "logo", "confidence": 0.48},
                    {"class_name": "diagram", "confidence": 0.45},
                ],
            )
        ]
    }

    result = build_picture_classification_layer(
        document,
        pages=[_page()],
        raw_visual_assets=[_asset("CONFLICT", source_id)],
        canonical_figures=[],
    )

    assert {issue.code for issue in result.issues} == {
        "PICTURE_CLASSIFICATION_LOW_CONFIDENCE",
        "PICTURE_CLASSIFICATION_CONFLICT",
    }
    assert {issue.page_number for issue in result.issues} == {1}
    assert set(result.records[0].warnings) == {
        "PICTURE_CLASSIFICATION_LOW_CONFIDENCE",
        "PICTURE_CLASSIFICATION_CONFLICT",
    }


def test_ids_are_deterministic_under_reversed_docling_input() -> None:
    top = _picture(
        "#/pictures/top",
        bbox=(100, 740, 250, 660),
        predictions=[{"class_name": "diagram", "confidence": 0.8}],
    )
    bottom = _picture(
        "#/pictures/bottom",
        bbox=(100, 400, 250, 300),
        predictions=[{"class_name": "chart", "confidence": 0.8}],
    )
    assets = [
        _asset("TOP", "#/pictures/top", bbox=(100, 60, 250, 140)),
        _asset("BOTTOM", "#/pictures/bottom", bbox=(100, 400, 250, 500)),
    ]

    def identities(pictures: list[dict[str, Any]]) -> dict[str, str]:
        result = build_picture_classification_layer(
            {"pictures": pictures},
            pages=[_page()],
            raw_visual_assets=assets,
            canonical_figures=[],
        )
        return {record.source_element_id: record.classification_id for record in result.records}

    assert (
        identities([top, bottom])
        == identities([bottom, top])
        == {
            "#/pictures/top": "PICCLS-P0001-0001",
            "#/pictures/bottom": "PICCLS-P0001-0002",
        }
    )


@pytest.mark.parametrize("field", ["minimum_confidence", "conflict_margin"])
def test_probability_thresholds_are_validated(field: str) -> None:
    kwargs = {field: 1.1}
    with pytest.raises(ValueError, match="between zero and one"):
        build_picture_classification_layer(
            None,
            pages=[_page()],
            raw_visual_assets=[],
            canonical_figures=[],
            **kwargs,
        )
