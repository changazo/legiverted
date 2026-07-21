from legiverted.reconcile.visuals import canonicalize_figures


def _caption(number: int, bbox: list[float]) -> dict[str, object]:
    return {
        "caption_id": f"P0001-CAP-{number}",
        "page_number": 1,
        "text": f"Figure {number}. Synthetic result.",
        "bbox": bbox,
    }


def test_same_figure_from_multiple_extractors_is_deduplicated() -> None:
    assets = [
        {
            "image_id": "IMG-A",
            "source": "pymupdf_embedded_image",
            "page_numbers": [1],
            "bboxes_by_page": {"1": [[100, 100, 400, 300]]},
            "sha256": "a" * 64,
            "width": 1200,
            "height": 800,
        },
        {
            "item_id": "DOCLING-PICTURE-1",
            "source": "docling_provenance_crop",
            "label": "picture",
            "page_number": 1,
            "bbox": [96, 96, 404, 304],
        },
    ]

    result = canonicalize_figures(
        assets,
        [_caption(1, [100, 310, 400, 335])],
        page_sizes={1: (612, 792)},
    )

    assert result.raw_visual_asset_count == 2
    assert result.canonical_figure_count == 1
    figure = result.canonical_figures[0]
    assert figure["asset_ids"] == ["DOCLING-PICTURE-1", "IMG-A"]
    assert figure["source_extractors"] == [
        "docling_provenance_crop",
        "pymupdf_embedded_image",
    ]
    assert figure["panel_count"] == 1
    assert "picture_classifications" not in figure
    assert all("picture_classifications" not in asset for asset in figure["assets"])


def test_assets_sharing_one_caption_are_grouped_as_multi_panel() -> None:
    assets = [
        {
            "asset_id": "PANEL-A",
            "source": "pymupdf_embedded_image",
            "page_number": 1,
            "bbox": [70, 120, 280, 320],
        },
        {
            "asset_id": "PANEL-B",
            "source": "pymupdf_embedded_image",
            "page_number": 1,
            "bbox": [300, 120, 520, 320],
        },
    ]

    result = canonicalize_figures(
        assets,
        [_caption(2, [70, 330, 520, 365])],
        page_sizes={1: (612, 792)},
    )

    assert result.canonical_figure_count == 1
    figure = result.canonical_figures[0]
    assert figure["is_multi_panel"] is True
    assert figure["panel_count"] == 2
    assert figure["asset_ids"] == ["PANEL-A", "PANEL-B"]
    assert figure["figure_number"] == "2"


def test_compound_raster_uses_caption_to_report_internal_panels() -> None:
    assets = [
        {
            "asset_id": "COMPOUND-FIGURE",
            "source": "docling_provenance_crop",
            "page_number": 1,
            "bbox": [70, 120, 520, 320],
        }
    ]
    caption = {
        "caption_id": "P0001-CAP-8",
        "page_number": 1,
        "text": (
            "Figure 8. Results for the short context (left subplot) and "
            "long contexts (center and right subplots)."
        ),
        "bbox": [70, 330, 520, 365],
    }

    result = canonicalize_figures(
        assets,
        [caption],
        page_sizes={1: (612, 792)},
    )

    assert result.canonical_figure_count == 1
    figure = result.canonical_figures[0]
    assert figure["asset_ids"] == ["COMPOUND-FIGURE"]
    assert figure["is_multi_panel"] is True
    assert figure["panel_count"] == 3


def test_nearby_logo_cannot_inherit_figure_caption() -> None:
    assets = [
        {
            "asset_id": "PUBLISHER-LOGO",
            "source": "pymupdf_embedded_image",
            "page_number": 1,
            "bbox": [70, 285, 92, 307],
            "path": "figures/publisher-logo.png",
            "inferred_caption": "Figure 3. Actual experiment.",
        },
        {
            "asset_id": "REAL-FIGURE",
            "source": "docling_provenance_crop",
            "page_number": 1,
            "bbox": [110, 100, 500, 280],
        },
    ]

    result = canonicalize_figures(
        assets,
        [_caption(3, [105, 290, 500, 320])],
        page_sizes={1: (612, 792)},
    )

    assert result.canonical_figure_count == 1
    assert result.canonical_figures[0]["asset_ids"] == ["REAL-FIGURE"]
    assert "PUBLISHER-LOGO" in result.unassigned_asset_ids
    assert any(
        issue["code"] == "FIGURE_CAPTION_ASSOCIATION_RISK"
        and issue["related_ids"] == ["PUBLISHER-LOGO"]
        for issue in result.issues
    )


def test_vertically_aligned_subfigures_share_explicit_common_caption() -> None:
    assets = [
        {
            "asset_id": "UPPER-DOCLING",
            "source": "docling_provenance_crop",
            "page_number": 2,
            "bbox": [70, 90, 540, 220],
        },
        {
            "asset_id": "UPPER-VECTOR",
            "source": "pymupdf_vector_drawings",
            "page_number": 2,
            "bbox": [66, 86, 544, 224],
        },
        {
            "asset_id": "LOWER-DOCLING",
            "source": "docling_provenance_crop",
            "page_number": 2,
            "bbox": [85, 245, 525, 390],
        },
        {
            "asset_id": "LOWER-VECTOR",
            "source": "pymupdf_vector_drawings",
            "page_number": 2,
            "bbox": [80, 240, 530, 395],
        },
    ]
    caption = {
        "caption_id": "P0002-CAP-3",
        "page_number": 2,
        "text": "Figure 3. Synthetic workflow (Fig. 3a) and evaluation (Fig. 3b).",
        "bbox": [60, 425, 550, 450],
    }

    result = canonicalize_figures(
        assets,
        [caption],
        page_sizes={1: (612, 792), 2: (612, 792)},
    )

    assert result.canonical_figure_count == 1
    figure = result.canonical_figures[0]
    assert figure["asset_ids"] == [
        "LOWER-DOCLING",
        "LOWER-VECTOR",
        "UPPER-DOCLING",
        "UPPER-VECTOR",
    ]
    assert len(figure["assets"]) == 4
    assert figure["source_extractors"] == [
        "docling_provenance_crop",
        "pymupdf_vector_drawings",
    ]
    assert figure["panel_count"] == 2
    assert figure["is_multi_panel"] is True
    assert figure["caption_id"] == "P0002-CAP-3"
    assert figure["caption_association_method"] == "spatial_multipanel_group"
    assert not any(issue["code"] == "FIGURE_CAPTION_ASSOCIATION_RISK" for issue in result.issues)


def test_edge_furniture_remains_unassigned_raw_visual_evidence() -> None:
    assets = [
        {
            "asset_id": "EDITORIAL-BANNER",
            "source": "pymupdf_vector_drawings",
            "page_number": 1,
            "bbox": [50, 45, 560, 115],
            "risk_flags": ["LIKELY_PAGE_FURNITURE", "PAGE_EDGE_PROXIMITY"],
            "drawing_count": 20,
            "primitive_count": 300,
            "text_line_overlap_count": 4,
        },
        {
            "asset_id": "PROMOTIONAL-BOX",
            "source": "pymupdf_vector_drawings",
            "page_number": 4,
            "bbox": [250, 560, 500, 750],
            "risk_flags": ["PAGE_EDGE_PROXIMITY"],
            "drawing_count": 20,
            "primitive_count": 1000,
            "text_line_overlap_count": 0,
        },
    ]

    result = canonicalize_figures(
        assets,
        page_sizes={page: (612, 792) for page in range(1, 5)},
    )

    assert result.raw_visual_asset_count == 2
    assert result.canonical_figure_count == 0
    assert result.unassigned_asset_ids == ("EDITORIAL-BANNER", "PROMOTIONAL-BOX")
    assert result.issues == ()


def test_confident_logo_classification_only_supports_furniture_filtering() -> None:
    asset = {
        "asset_id": "CLASSIFIED-ASSET",
        "source": "docling_provenance_crop",
        "label": "picture",
        "page_number": 1,
        "bbox": [12, 18, 300, 58],
        "picture_classifications": [
            {
                "classification_label": "logo",
                "confidence": 0.97,
                "classifier_id": "DocumentPictureClassifier-v2.5",
            }
        ],
    }

    result = canonicalize_figures([asset], page_sizes={1: (612, 792)})

    assert result.canonical_figure_count == 0
    assert result.unassigned_asset_ids == ("CLASSIFIED-ASSET",)


def test_negative_classification_propagates_across_cross_extractor_duplicate() -> None:
    classified = {
        "asset_id": "DOCLING-SIGNATURE",
        "source": "docling_provenance_crop",
        "label": "picture",
        "page_number": 1,
        "bbox": [12, 18, 300, 58],
        "picture_classifications": [
            {
                "classification_label": "signature",
                "confidence": 0.97,
                "classifier_id": "local-classifier@fixture-revision",
            }
        ],
    }
    duplicate = {
        "asset_id": "PYMUPDF-SAME-SIGNATURE",
        "source": "pymupdf_embedded_image",
        "label": "picture",
        "page_number": 1,
        "bbox": [12, 18, 300, 58],
    }

    result = canonicalize_figures(
        [classified, duplicate],
        page_sizes={1: (612, 792)},
    )

    assert result.canonical_figure_count == 0
    assert result.unassigned_asset_ids == (
        "DOCLING-SIGNATURE",
        "PYMUPDF-SAME-SIGNATURE",
    )


def test_logo_classification_without_geometric_support_does_not_decide_status() -> None:
    asset = {
        "asset_id": "CENTERED-LOGO-LABEL",
        "source": "docling_provenance_crop",
        "label": "picture",
        "page_number": 1,
        "bbox": [90, 160, 520, 550],
        "picture_classifications": [
            {
                "classification_label": "logo",
                "confidence": 0.99,
                "classifier_id": "DocumentPictureClassifier-v2.5",
            }
        ],
    }

    result = canonicalize_figures([asset], page_sizes={1: (612, 792)})

    assert result.canonical_figure_count == 1
    assert result.canonical_figures[0]["asset_ids"] == ["CENTERED-LOGO-LABEL"]


def test_positive_picture_classification_does_not_promote_without_figure_gates() -> None:
    asset = {
        "asset_id": "UNRESOLVED-CHART",
        "source": "docling_provenance_crop",
        "label": "picture",
        "page_number": 1,
        "bbox": [80, 90, 480, 300],
        "picture_classifications": [
            {
                "classification_label": "chart",
                "confidence": 0.99,
                "classifier_id": "DocumentPictureClassifier-v2.5",
            }
        ],
    }

    result = canonicalize_figures([asset], page_sizes={1: (612, 792)})

    # Existing geometry/caption gates still decide canonical scholarly status;
    # classification is retained as metadata on the resulting candidate.
    assert result.canonical_figure_count == 1
    assert result.canonical_figures[0]["caption"] is None
    assert (
        result.canonical_figures[0]["picture_classifications"][0]["classification_label"] == "chart"
    )


def test_spatial_caption_overrides_page_edge_furniture_prior() -> None:
    asset = {
        "asset_id": "TOP-FIGURE",
        "source": "pymupdf_vector_drawings",
        "page_number": 1,
        "bbox": [60, 45, 550, 125],
        "risk_flags": ["LIKELY_PAGE_FURNITURE", "PAGE_EDGE_PROXIMITY"],
    }

    result = canonicalize_figures(
        [asset],
        [_caption(1, [60, 130, 550, 155])],
        page_sizes={1: (612, 792)},
    )

    assert result.canonical_figure_count == 1
    assert result.canonical_figures[0]["asset_ids"] == ["TOP-FIGURE"]


def test_contained_colorbar_joins_figure_but_external_logo_stays_unassigned() -> None:
    caption = _caption(5, [80, 340, 500, 370])
    assets = [
        {
            "asset_id": "MAIN-FIGURE",
            "source": "docling_provenance_crop",
            "page_number": 1,
            "bbox": [80, 100, 500, 330],
        },
        {
            "asset_id": "INTERNAL-COLORBAR",
            "source": "pymupdf_embedded_image",
            "page_number": 1,
            "bbox": [140, 290, 420, 298],
            "width": 1200,
            "height": 34,
            "inferred_caption": caption["text"],
        },
        {
            "asset_id": "EXTERNAL-LOGO",
            "source": "pymupdf_embedded_image",
            "page_number": 1,
            "bbox": [45, 300, 67, 322],
            "path": "figures/publisher-logo.png",
            "inferred_caption": caption["text"],
        },
    ]

    result = canonicalize_figures(
        assets,
        [caption],
        page_sizes={1: (612, 792)},
    )

    assert result.canonical_figure_count == 1
    figure = result.canonical_figures[0]
    assert figure["asset_ids"] == ["INTERNAL-COLORBAR", "MAIN-FIGURE"]
    assert figure["panel_count"] == 1
    assert figure["is_multi_panel"] is False
    assert figure["caption_association_method"] == "spatial_with_contained_accessory"
    assert figure["source_extractors"] == [
        "docling_provenance_crop",
        "pymupdf_embedded_image",
    ]
    assert "EXTERNAL-LOGO" in result.unassigned_asset_ids
    assert [issue["related_ids"] for issue in result.issues] == [["EXTERNAL-LOGO"]]
