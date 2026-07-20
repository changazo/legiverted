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
