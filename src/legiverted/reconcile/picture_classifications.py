from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from legiverted.models import (
    BoundingBox,
    PageRecord,
    PictureClassificationPredictionRecord,
    PictureClassificationProvenanceRecord,
    PictureClassificationRecord,
    QAIssue,
    QualityDimension,
)

_LOW_CONFIDENCE = 0.50
_CONFLICT_MARGIN = 0.08
_MINIMUM_GEOMETRY_LINK = 0.70


@dataclass(frozen=True)
class _PictureCandidate:
    source_element_id: str
    page_number: int
    bbox: BoundingBox | None
    predictions: tuple[PictureClassificationPredictionRecord, ...]
    source_provenance: tuple[PictureClassificationProvenanceRecord, ...]


@dataclass(frozen=True)
class _AssetPlacement:
    asset_id: str
    source_element_id: str | None
    page_number: int
    bbox: BoundingBox | None


@dataclass(frozen=True)
class PictureClassificationLayerResult:
    """Canonical classification records without changing visual-asset identity."""

    records: tuple[PictureClassificationRecord, ...]
    issues: tuple[QAIssue, ...]
    detected_picture_count: int
    classified_picture_count: int
    unresolved_picture_classification_count: int
    prediction_count: int

    @property
    def classified_record_count(self) -> int:
        """Return page-local records; manifest counts remain source-item based."""

        return len(self.records)

    @property
    def rows(self) -> tuple[dict[str, Any], ...]:
        return tuple(record.model_dump(mode="json") for record in self.records)

    @property
    def counts(self) -> dict[str, int]:
        return {
            "detected_pictures": self.detected_picture_count,
            "classified_pictures": self.classified_picture_count,
            "unresolved_picture_classifications": (self.unresolved_picture_classification_count),
            "picture_classification_predictions": self.prediction_count,
            "picture_classification_records": self.classified_record_count,
        }

    @property
    def raw_asset_updates(self) -> dict[str, dict[str, Any]]:
        return _classification_updates(self.records, link_field="raw_asset_id")

    @property
    def canonical_figure_updates(self) -> dict[str, dict[str, Any]]:
        return _classification_updates(self.records, link_field="canonical_figure_id")


def _classification_updates(
    records: Sequence[PictureClassificationRecord],
    *,
    link_field: str,
) -> dict[str, dict[str, Any]]:
    collected: dict[str, list[PictureClassificationRecord]] = {}
    for record in records:
        linked_id = getattr(record, link_field)
        if not isinstance(linked_id, str) or not linked_id:
            continue
        collected.setdefault(linked_id, []).append(record)
    return {
        linked_id: {
            "picture_classification_ids": sorted(
                {record.classification_id for record in linked_records}
            ),
            "picture_classifications": [
                prediction.model_dump(mode="json")
                for prediction in _deduplicate_predictions(
                    [
                        prediction
                        for record in linked_records
                        for prediction in record.picture_classifications
                    ]
                )
            ],
        }
        for linked_id, linked_records in sorted(collected.items())
    }


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if 0.0 <= result <= 1.0 else None


def _prediction(
    value: Mapping[str, Any],
    *,
    fallback_classifier: str | None,
) -> PictureClassificationPredictionRecord | None:
    label_value = value.get(
        "class_name",
        value.get("classification_label", value.get("label")),
    )
    confidence = _number(value.get("confidence", value.get("score")))
    if label_value is None or confidence is None:
        return None
    label = str(label_value).strip()
    if not label:
        return None
    classifier_value = value.get(
        "created_by",
        value.get("classifier_id", value.get("model_id", fallback_classifier)),
    )
    classifier = str(classifier_value).strip() if classifier_value is not None else None
    return PictureClassificationPredictionRecord(
        classification_label=label,
        confidence=confidence,
        classifier_id=classifier or None,
    )


def _deduplicate_predictions(
    values: Sequence[PictureClassificationPredictionRecord],
) -> tuple[PictureClassificationPredictionRecord, ...]:
    # Current Docling output mirrors predictions from ``meta`` into the legacy
    # ``annotations`` field. Classifier strings are not guaranteed to match
    # across those representations, so collapse exact label/score mirrors
    # before applying the richer label/classifier identity.
    exact: dict[tuple[str, float], PictureClassificationPredictionRecord] = {}
    for prediction in values:
        exact_key = (prediction.classification_label.casefold(), prediction.confidence)
        current = exact.get(exact_key)
        if current is None or (not current.classifier_id and prediction.classifier_id):
            exact[exact_key] = prediction

    by_identity: dict[tuple[str, str], PictureClassificationPredictionRecord] = {}
    for prediction in exact.values():
        identity_key = (
            prediction.classification_label.casefold(),
            (prediction.classifier_id or "").casefold(),
        )
        current = by_identity.get(identity_key)
        if current is None or prediction.confidence > current.confidence:
            by_identity[identity_key] = prediction

    # Docling's compatibility annotation can omit the classifier while the
    # equivalent current meta prediction carries it. Retain the richer copy.
    labelled_classifiers = {
        prediction.classification_label.casefold()
        for prediction in by_identity.values()
        if prediction.classifier_id
    }
    result = [
        prediction
        for prediction in by_identity.values()
        if prediction.classifier_id
        or prediction.classification_label.casefold() not in labelled_classifiers
    ]
    result.sort(
        key=lambda prediction: (
            -prediction.confidence,
            prediction.classification_label.casefold(),
            (prediction.classifier_id or "").casefold(),
        )
    )
    return tuple(result)


def _picture_predictions(
    item: Mapping[str, Any],
    *,
    classifier_model_id: str | None = None,
) -> tuple[PictureClassificationPredictionRecord, ...]:
    predictions: list[PictureClassificationPredictionRecord] = []
    meta = item.get("meta")
    if isinstance(meta, Mapping):
        classification = meta.get("classification")
        if isinstance(classification, Mapping):
            classifier_value = classification.get(
                "created_by",
                classification.get("classifier_id", classification.get("model_id")),
            )
            classifier = str(classifier_value).strip() if classifier_value is not None else None
            raw_predictions = classification.get("predictions", [])
            if isinstance(raw_predictions, Sequence) and not isinstance(
                raw_predictions, (str, bytes)
            ):
                for raw_prediction in raw_predictions:
                    if isinstance(raw_prediction, Mapping):
                        parsed = _prediction(
                            raw_prediction,
                            fallback_classifier=classifier,
                        )
                        if parsed is not None:
                            predictions.append(parsed)

    annotations = item.get("annotations", [])
    if (
        not predictions
        and isinstance(annotations, Sequence)
        and not isinstance(annotations, (str, bytes))
    ):
        for annotation in annotations:
            if not isinstance(annotation, Mapping):
                continue
            if str(annotation.get("kind", "")).casefold() != "classification":
                continue
            classifier_value = annotation.get("provenance")
            classifier = str(classifier_value).strip() if classifier_value is not None else None
            raw_predictions = annotation.get("predicted_classes", [])
            if not isinstance(raw_predictions, Sequence) or isinstance(
                raw_predictions, (str, bytes)
            ):
                continue
            for raw_prediction in raw_predictions:
                if isinstance(raw_prediction, Mapping):
                    parsed = _prediction(raw_prediction, fallback_classifier=classifier)
                    if parsed is not None:
                        predictions.append(parsed)
    normalized = _deduplicate_predictions(predictions)
    if classifier_model_id:
        normalized = tuple(
            prediction.model_copy(update={"classifier_id": classifier_model_id})
            for prediction in normalized
        )
    return normalized


def _asset_predictions(
    asset: Mapping[str, Any],
    *,
    classifier_model_id: str | None = None,
) -> tuple[PictureClassificationPredictionRecord, ...]:
    """Normalize predictions already retained on a raw visual asset."""

    raw_predictions = asset.get("picture_classifications", [])
    if not isinstance(raw_predictions, Sequence) or isinstance(raw_predictions, (str, bytes)):
        return ()
    predictions = [
        parsed
        for value in raw_predictions
        if isinstance(value, Mapping)
        and (parsed := _prediction(value, fallback_classifier=None)) is not None
    ]
    normalized = _deduplicate_predictions(predictions)
    if classifier_model_id:
        normalized = tuple(
            prediction.model_copy(update={"classifier_id": classifier_model_id})
            for prediction in normalized
        )
    return normalized


def bbox_from_docling_provenance(
    provenance: Mapping[str, Any],
    *,
    page_height: float,
) -> BoundingBox | None:
    """Convert Docling coordinates to the physical top-left PDF coordinate system."""

    raw_bbox = provenance.get("bbox")
    if not isinstance(raw_bbox, Mapping):
        return None
    values = (
        raw_bbox.get("l", raw_bbox.get("left")),
        raw_bbox.get("t", raw_bbox.get("top")),
        raw_bbox.get("r", raw_bbox.get("right")),
        raw_bbox.get("b", raw_bbox.get("bottom")),
    )
    if any(value is None for value in values):
        return None
    try:
        left, top, right, bottom = (float(value) for value in values)
    except (TypeError, ValueError):
        return None
    origin = str(
        provenance.get(
            "coord_origin",
            raw_bbox.get("coord_origin", "TOPLEFT"),
        )
    ).upper()
    if "BOTTOM" in origin:
        converted_top = page_height - top
        converted_bottom = page_height - bottom
        top, bottom = min(converted_top, converted_bottom), max(converted_top, converted_bottom)
    else:
        top, bottom = min(top, bottom), max(top, bottom)
    left, right = min(left, right), max(left, right)
    if right <= left or bottom <= top:
        return None
    return BoundingBox(x0=left, y0=top, x1=right, y1=bottom)


def _source_provenance_fields(
    provenance: Mapping[str, Any],
) -> tuple[BoundingBox | None, str | None, tuple[int, int] | None]:
    """Retain Docling's original box/origin alongside physical coordinates."""

    raw_bbox = provenance.get("bbox")
    docling_bbox: BoundingBox | None = None
    if isinstance(raw_bbox, Mapping):
        values = (
            raw_bbox.get("l", raw_bbox.get("left")),
            raw_bbox.get("t", raw_bbox.get("top")),
            raw_bbox.get("r", raw_bbox.get("right")),
            raw_bbox.get("b", raw_bbox.get("bottom")),
        )
        if all(value is not None for value in values):
            try:
                left, top, right, bottom = (float(value) for value in values)
                docling_bbox = BoundingBox(x0=left, y0=top, x1=right, y1=bottom)
            except (TypeError, ValueError):
                docling_bbox = None
    origin_value = provenance.get(
        "coord_origin",
        raw_bbox.get("coord_origin") if isinstance(raw_bbox, Mapping) else None,
    )
    docling_origin = str(origin_value) if origin_value is not None else None
    raw_charspan = provenance.get("charspan")
    docling_charspan: tuple[int, int] | None = None
    if (
        isinstance(raw_charspan, Sequence)
        and not isinstance(raw_charspan, (str, bytes))
        and len(raw_charspan) == 2
    ):
        try:
            docling_charspan = (int(raw_charspan[0]), int(raw_charspan[1]))
        except (TypeError, ValueError):
            docling_charspan = None
    return docling_bbox, docling_origin, docling_charspan


def _union_bboxes(values: Sequence[BoundingBox]) -> BoundingBox | None:
    if not values:
        return None
    return BoundingBox(
        x0=min(value.x0 for value in values),
        y0=min(value.y0 for value in values),
        x1=max(value.x1 for value in values),
        y1=max(value.y1 for value in values),
    )


def _picture_candidates(
    document: Mapping[str, Any] | None,
    pages: Sequence[PageRecord],
    *,
    classification_requested: bool,
    classifier_model_id: str | None,
) -> tuple[
    list[_PictureCandidate],
    int,
    int,
    int,
    set[str],
    list[QAIssue],
]:
    if document is None:
        return [], 0, 0, 0, set(), []
    raw_pictures = document.get("pictures", [])
    if not isinstance(raw_pictures, Sequence) or isinstance(raw_pictures, (str, bytes)):
        return [], 0, 0, 0, set(), []
    page_heights = {page.page_number: page.height for page in pages}
    candidates: list[_PictureCandidate] = []
    issues: list[QAIssue] = []
    detected = 0
    classified = 0
    prediction_count = 0
    unresolved_source_ids: set[str] = set()
    for index, item in enumerate(raw_pictures):
        if not isinstance(item, Mapping):
            continue
        detected += 1
        predictions = _picture_predictions(item, classifier_model_id=classifier_model_id)
        source_element_id = str(item.get("self_ref") or f"#/pictures/{index}")
        provenance = item.get("prov", [])
        page_boxes: dict[int, list[BoundingBox]] = {}
        page_provenance: dict[int, list[PictureClassificationProvenanceRecord]] = {}
        represented_pages: set[int] = set()
        if isinstance(provenance, Sequence) and not isinstance(provenance, (str, bytes)):
            for raw_provenance in provenance:
                if not isinstance(raw_provenance, Mapping):
                    continue
                page_value = raw_provenance.get("page_no")
                if page_value is None:
                    continue
                try:
                    page_number = int(page_value)
                except (TypeError, ValueError):
                    continue
                if page_number not in page_heights:
                    continue
                represented_pages.add(page_number)
                bbox = bbox_from_docling_provenance(
                    raw_provenance,
                    page_height=page_heights[page_number],
                )
                docling_bbox, docling_origin, docling_charspan = _source_provenance_fields(
                    raw_provenance
                )
                page_provenance.setdefault(page_number, []).append(
                    PictureClassificationProvenanceRecord(
                        page_number=page_number,
                        bbox=bbox,
                        coordinate_origin="TOPLEFT_PHYSICAL",
                        docling_bbox=docling_bbox,
                        docling_coordinate_origin=docling_origin,
                        docling_charspan=docling_charspan,
                    )
                )
                if bbox is not None:
                    page_boxes.setdefault(page_number, []).append(bbox)
        if not predictions:
            if classification_requested:
                unresolved_source_ids.add(source_element_id)
                issue_pages: list[int | None] = list(sorted(represented_pages))
                if not issue_pages:
                    issue_pages.append(None)
                for issue_page_number in issue_pages:
                    issues.append(
                        _issue(
                            code="PICTURE_CLASSIFICATION_FAILED",
                            message=(
                                "Docling detected a picture but returned no usable local "
                                "classification prediction."
                            ),
                            page_number=issue_page_number,
                            related_ids=[source_element_id],
                            evidence={
                                "source_element_id": source_element_id,
                                "classification_requested": True,
                            },
                            dimension="completeness",
                            remediation=(
                                "Inspect the local classifier diagnostics and original visual."
                            ),
                        )
                    )
            continue
        classified += 1
        prediction_count += len(predictions)
        if not represented_pages:
            unresolved_source_ids.add(source_element_id)
            issues.append(
                QAIssue(
                    severity="warning",
                    code="PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED",
                    message="A Docling picture classification has no valid physical-page provenance.",
                    dimension="citation",
                    related_ids=[source_element_id],
                    evidence={"source_element_id": source_element_id},
                    suggested_remediation=(
                        "Inspect the Docling picture provenance and the original PDF page."
                    ),
                )
            )
            continue
        for page_number in sorted(represented_pages):
            candidates.append(
                _PictureCandidate(
                    source_element_id=source_element_id,
                    page_number=page_number,
                    bbox=_union_bboxes(page_boxes.get(page_number, [])),
                    predictions=predictions,
                    source_provenance=tuple(
                        sorted(
                            page_provenance.get(page_number, []),
                            key=lambda value: (
                                value.bbox.y0 if value.bbox else float("inf"),
                                value.bbox.x0 if value.bbox else float("inf"),
                                value.bbox.y1 if value.bbox else float("inf"),
                                value.bbox.x1 if value.bbox else float("inf"),
                                value.coordinate_origin,
                            ),
                        )
                    ),
                )
            )
    candidates.sort(
        key=lambda candidate: (
            candidate.page_number,
            candidate.bbox.y0 if candidate.bbox else float("inf"),
            candidate.bbox.x0 if candidate.bbox else float("inf"),
            candidate.source_element_id,
        )
    )
    return (
        candidates,
        detected,
        classified,
        prediction_count,
        unresolved_source_ids,
        issues,
    )


def _as_bbox(value: Any) -> BoundingBox | None:
    if isinstance(value, Mapping):
        values = (
            value.get("x0", value.get("l", value.get("left"))),
            value.get("y0", value.get("t", value.get("top"))),
            value.get("x1", value.get("r", value.get("right"))),
            value.get("y1", value.get("b", value.get("bottom"))),
        )
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)) and len(value) == 4:
        values = tuple(value)
    else:
        return None
    if any(item is None for item in values):
        return None
    try:
        x0, y0, x1, y1 = (float(item) for item in values)
    except (TypeError, ValueError):
        return None
    if x1 <= x0 or y1 <= y0:
        return None
    return BoundingBox(x0=x0, y0=y0, x1=x1, y1=y1)


def _asset_id(asset: Mapping[str, Any], index: int) -> str:
    for key in ("asset_id", "image_id", "item_id", "id"):
        value = asset.get(key)
        if value:
            return str(value)
    return f"VISUAL-ASSET-{index:04d}"


def _asset_placements(
    raw_visual_assets: Sequence[Mapping[str, Any]],
) -> list[_AssetPlacement]:
    placements: list[_AssetPlacement] = []
    for index, asset in enumerate(raw_visual_assets, start=1):
        asset_id = _asset_id(asset, index)
        source_ref_value = asset.get("self_ref", asset.get("source_element_id"))
        source_ref = str(source_ref_value) if source_ref_value else None
        direct_page = asset.get("page_number", asset.get("page"))
        if direct_page is not None:
            try:
                page_number = int(direct_page)
            except (TypeError, ValueError):
                continue
            placements.append(
                _AssetPlacement(asset_id, source_ref, page_number, _as_bbox(asset.get("bbox")))
            )
            continue
        page_numbers = asset.get("page_numbers", [])
        boxes_by_page = asset.get("bboxes_by_page", {})
        if not isinstance(page_numbers, Sequence) or isinstance(page_numbers, (str, bytes)):
            continue
        for raw_page_number in page_numbers:
            try:
                page_number = int(raw_page_number)
            except (TypeError, ValueError):
                continue
            raw_boxes = (
                boxes_by_page.get(str(page_number), boxes_by_page.get(page_number, []))
                if isinstance(boxes_by_page, Mapping)
                else []
            )
            boxes = (
                [_as_bbox(value) for value in raw_boxes]
                if isinstance(raw_boxes, Sequence) and not isinstance(raw_boxes, (str, bytes))
                else []
            )
            valid_boxes = [value for value in boxes if value is not None]
            if valid_boxes:
                placements.extend(
                    _AssetPlacement(asset_id, source_ref, page_number, bbox) for bbox in valid_boxes
                )
            else:
                placements.append(_AssetPlacement(asset_id, source_ref, page_number, None))
    return placements


def _document_picture_sources(
    document: Mapping[str, Any] | None,
) -> tuple[set[str], set[str]]:
    if document is None:
        return set(), set()
    pictures = document.get("pictures", [])
    if not isinstance(pictures, Sequence) or isinstance(pictures, (str, bytes)):
        return set(), set()
    detected: set[str] = set()
    classified: set[str] = set()
    for index, item in enumerate(pictures):
        if not isinstance(item, Mapping):
            continue
        source_element_id = str(item.get("self_ref") or f"#/pictures/{index}")
        detected.add(source_element_id)
        if _picture_predictions(item):
            classified.add(source_element_id)
    return detected, classified


def _supplement_candidates_from_raw_assets(
    candidates: Sequence[_PictureCandidate],
    *,
    document: Mapping[str, Any] | None,
    raw_visual_assets: Sequence[Mapping[str, Any]],
    placements: Sequence[_AssetPlacement],
    classifier_model_id: str | None,
) -> tuple[list[_PictureCandidate], int, int, int, set[str], list[QAIssue]]:
    """Recover classification metadata retained only on raw Docling assets.

    ``document.json`` remains authoritative. Raw rows are used when a partial
    or cached export retained the classifier metadata and physical placement
    but omitted the corresponding picture entry. Mirrored predictions are
    merged deterministically and never create a duplicate record.
    """

    document_detected, document_classified = _document_picture_sources(document)
    document_keys = {
        (candidate.source_element_id, candidate.page_number) for candidate in candidates
    }
    by_key = {
        (candidate.source_element_id, candidate.page_number): candidate for candidate in candidates
    }
    placements_by_asset: dict[str, list[_AssetPlacement]] = {}
    for placement in placements:
        placements_by_asset.setdefault(placement.asset_id, []).append(placement)

    raw_predictions_by_source: dict[str, list[PictureClassificationPredictionRecord]] = {}
    issues: list[QAIssue] = []
    unresolved_source_ids: set[str] = set()
    unidentified_source_count = 0
    unidentified_prediction_count = 0
    for index, asset in enumerate(raw_visual_assets, start=1):
        predictions = _asset_predictions(asset, classifier_model_id=classifier_model_id)
        if not predictions:
            continue
        asset_id = _asset_id(asset, index)
        source_value = asset.get("self_ref", asset.get("source_element_id"))
        source_element_id = str(source_value).strip() if source_value is not None else ""
        asset_placements = placements_by_asset.get(asset_id, [])
        if not source_element_id:
            unresolved_id = f"raw-asset:{asset_id}"
            unresolved_source_ids.add(unresolved_id)
            unidentified_source_count += 1
            unidentified_prediction_count += len(predictions)
            issues.append(
                QAIssue(
                    severity="warning",
                    code="PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED",
                    message=(
                        "A retained raw-asset classification has no Docling "
                        "source-element identifier."
                    ),
                    dimension="citation",
                    page_number=(asset_placements[0].page_number if asset_placements else None),
                    related_ids=[asset_id],
                    evidence={"raw_asset_id": asset_id},
                    suggested_remediation=(
                        "Inspect the raw visual record and Docling picture provenance."
                    ),
                )
            )
            continue

        raw_predictions_by_source.setdefault(source_element_id, []).extend(predictions)
        if not asset_placements:
            unresolved_source_ids.add(source_element_id)
            issues.append(
                QAIssue(
                    severity="warning",
                    code="PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED",
                    message=(
                        "A retained raw-asset classification has no valid physical-page placement."
                    ),
                    dimension="citation",
                    related_ids=[source_element_id, asset_id],
                    evidence={
                        "source_element_id": source_element_id,
                        "raw_asset_id": asset_id,
                    },
                    suggested_remediation=(
                        "Inspect the raw visual record and Docling picture provenance."
                    ),
                )
            )
            continue

        for placement in asset_placements:
            key = (source_element_id, placement.page_number)
            current = by_key.get(key)
            merged_predictions = _deduplicate_predictions(
                [*(current.predictions if current else ()), *predictions]
            )
            if current is not None and key in document_keys:
                by_key[key] = _PictureCandidate(
                    source_element_id=current.source_element_id,
                    page_number=current.page_number,
                    bbox=current.bbox,
                    predictions=merged_predictions,
                    source_provenance=current.source_provenance,
                )
                continue

            provenance = PictureClassificationProvenanceRecord(
                page_number=placement.page_number,
                bbox=placement.bbox,
                coordinate_origin="TOPLEFT_PHYSICAL",
            )
            raw_provenance = [*(current.source_provenance if current else ()), provenance]
            unique_provenance = {
                (
                    value.page_number,
                    tuple(value.bbox.as_list()) if value.bbox else None,
                    value.coordinate_origin,
                ): value
                for value in raw_provenance
            }
            ordered_provenance = tuple(
                unique_provenance[key]
                for key in sorted(
                    unique_provenance,
                    key=lambda value: (
                        value[0],
                        value[1] if value[1] is not None else (float("inf"),) * 4,
                        value[2],
                    ),
                )
            )
            boxes = [value.bbox for value in ordered_provenance if value.bbox is not None]
            by_key[key] = _PictureCandidate(
                source_element_id=source_element_id,
                page_number=placement.page_number,
                bbox=_union_bboxes(boxes),
                predictions=merged_predictions,
                source_provenance=ordered_provenance,
            )

    normalized_by_source = {
        source_id: _deduplicate_predictions(predictions)
        for source_id, predictions in raw_predictions_by_source.items()
    }
    newly_detected = set(normalized_by_source) - document_detected
    newly_classified = set(normalized_by_source) - document_classified
    prediction_count = sum(len(normalized_by_source[source_id]) for source_id in newly_classified)
    merged_candidates = sorted(
        by_key.values(),
        key=lambda candidate: (
            candidate.page_number,
            candidate.bbox.y0 if candidate.bbox else float("inf"),
            candidate.bbox.x0 if candidate.bbox else float("inf"),
            candidate.source_element_id,
        ),
    )
    return (
        merged_candidates,
        len(newly_detected) + unidentified_source_count,
        len(newly_classified) + unidentified_source_count,
        prediction_count + unidentified_prediction_count,
        unresolved_source_ids,
        issues,
    )


def _area(value: BoundingBox) -> float:
    return max(0.0, value.x1 - value.x0) * max(0.0, value.y1 - value.y0)


def _overlap_score(left: BoundingBox | None, right: BoundingBox | None) -> float:
    if left is None or right is None:
        return 0.0
    width = max(0.0, min(left.x1, right.x1) - max(left.x0, right.x0))
    height = max(0.0, min(left.y1, right.y1) - max(left.y0, right.y0))
    intersection = width * height
    if intersection <= 0:
        return 0.0
    smaller = min(_area(left), _area(right))
    union = _area(left) + _area(right) - intersection
    containment = intersection / smaller if smaller > 0 else 0.0
    iou = intersection / union if union > 0 else 0.0
    return max(containment, iou)


def _link_raw_asset(
    candidate: _PictureCandidate,
    placements: Sequence[_AssetPlacement],
) -> tuple[str | None, float, str, bool]:
    same_page = [
        placement for placement in placements if placement.page_number == candidate.page_number
    ]
    exact = [
        placement
        for placement in same_page
        if placement.source_element_id == candidate.source_element_id
    ]
    exact_ids = sorted({placement.asset_id for placement in exact})
    if len(exact_ids) == 1:
        return exact_ids[0], 1.0, "docling_self_ref", False
    if len(exact_ids) > 1:
        scored_exact = sorted(
            (
                _overlap_score(candidate.bbox, placement.bbox),
                placement.asset_id,
            )
            for placement in exact
        )
        best_score, best_id = scored_exact[-1]
        runner_up = scored_exact[-2][0]
        if best_score >= _MINIMUM_GEOMETRY_LINK and best_score - runner_up >= 0.10:
            return best_id, best_score, "docling_self_ref_and_geometry", False
        return None, best_score, "unresolved", True

    scores_by_asset: dict[str, float] = {}
    for placement in same_page:
        score = _overlap_score(candidate.bbox, placement.bbox)
        scores_by_asset[placement.asset_id] = max(
            score,
            scores_by_asset.get(placement.asset_id, 0.0),
        )
    ranked = sorted(
        ((score, asset_id) for asset_id, score in scores_by_asset.items()),
        key=lambda item: (-item[0], item[1]),
    )
    if not ranked or ranked[0][0] < _MINIMUM_GEOMETRY_LINK:
        return None, ranked[0][0] if ranked else 0.0, "unresolved", False
    if len(ranked) > 1 and ranked[0][0] - ranked[1][0] < 0.10:
        return None, ranked[0][0], "unresolved", True
    return ranked[0][1], ranked[0][0], "geometry", False


def _canonical_figure_link(
    asset_id: str | None,
    page_number: int,
    canonical_figures: Sequence[Mapping[str, Any]],
) -> tuple[str | None, str, bool]:
    if asset_id is None:
        return None, "not_linked", False
    matches: list[str] = []
    for figure in canonical_figures:
        figure_page = figure.get("page_number", figure.get("page"))
        try:
            if figure_page is not None and int(figure_page) != page_number:
                continue
        except (TypeError, ValueError):
            continue
        asset_ids = figure.get("asset_ids", [])
        if not isinstance(asset_ids, Sequence) or isinstance(asset_ids, (str, bytes)):
            continue
        if asset_id not in {str(value) for value in asset_ids}:
            continue
        figure_id = figure.get("canonical_figure_id", figure.get("figure_id"))
        if figure_id:
            matches.append(str(figure_id))
    matches = sorted(set(matches))
    if len(matches) == 1:
        return matches[0], "raw_asset_membership", False
    if len(matches) > 1:
        return None, "unresolved", True
    return None, "not_linked", False


def _issue(
    *,
    code: str,
    message: str,
    page_number: int | None,
    related_ids: Sequence[str],
    evidence: Mapping[str, Any],
    dimension: QualityDimension,
    remediation: str,
) -> QAIssue:
    return QAIssue(
        severity="warning",
        code=code,
        message=message,
        dimension=dimension,
        page_number=page_number,
        related_ids=sorted(set(related_ids)),
        evidence=dict(evidence),
        suggested_remediation=remediation,
    )


def build_picture_classification_layer(
    document: Mapping[str, Any] | None,
    *,
    pages: Sequence[PageRecord],
    raw_visual_assets: Sequence[Mapping[str, Any]],
    canonical_figures: Sequence[Mapping[str, Any]],
    classification_requested: bool = True,
    classifier_model_id: str | None = None,
    minimum_confidence: float = _LOW_CONFIDENCE,
    conflict_margin: float = _CONFLICT_MARGIN,
) -> PictureClassificationLayerResult:
    """Import Docling classification metadata without promoting visual assets.

    A classification is linked first through the Docling ``self_ref`` retained
    on a raw asset, then through conservative page-local geometry. Canonical
    figure membership is only inherited from the already-completed visual
    canonicalization; the classifier never creates or promotes a figure.
    """

    if not 0.0 <= minimum_confidence <= 1.0:
        raise ValueError("minimum_confidence must be between zero and one")
    if not 0.0 <= conflict_margin <= 1.0:
        raise ValueError("conflict_margin must be between zero and one")

    (
        candidates,
        detected,
        classified,
        prediction_count,
        unresolved_source_ids,
        issues,
    ) = _picture_candidates(
        document,
        pages,
        classification_requested=classification_requested,
        classifier_model_id=classifier_model_id,
    )
    placements = _asset_placements(raw_visual_assets)
    (
        candidates,
        supplemental_detected,
        supplemental_classified,
        supplemental_prediction_count,
        supplemental_unresolved,
        supplemental_issues,
    ) = _supplement_candidates_from_raw_assets(
        candidates,
        document=document,
        raw_visual_assets=raw_visual_assets,
        placements=placements,
        classifier_model_id=classifier_model_id,
    )
    detected += supplemental_detected
    classified += supplemental_classified
    prediction_count += supplemental_prediction_count
    unresolved_source_ids.update(supplemental_unresolved)
    issues.extend(supplemental_issues)
    recovered_source_ids = {candidate.source_element_id for candidate in candidates}
    unresolved_source_ids.difference_update(recovered_source_ids)
    issues = [
        issue
        for issue in issues
        if not (
            issue.code
            in {
                "PICTURE_CLASSIFICATION_FAILED",
                "PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED",
            }
            and recovered_source_ids.intersection(issue.related_ids)
        )
    ]
    counters: dict[int, int] = {}
    records: list[PictureClassificationRecord] = []
    for candidate in candidates:
        counters[candidate.page_number] = counters.get(candidate.page_number, 0) + 1
        classification_id = (
            f"PICCLS-P{candidate.page_number:04d}-{counters[candidate.page_number]:04d}"
        )
        (
            raw_asset_id,
            link_confidence,
            raw_asset_link_method,
            ambiguous_asset,
        ) = _link_raw_asset(
            candidate,
            placements,
        )
        (
            canonical_figure_id,
            canonical_figure_link_method,
            ambiguous_figure,
        ) = _canonical_figure_link(
            raw_asset_id,
            candidate.page_number,
            canonical_figures,
        )
        warning_codes: list[str] = []
        related_ids = [classification_id, candidate.source_element_id]
        if raw_asset_id:
            related_ids.append(raw_asset_id)
        if canonical_figure_id:
            related_ids.append(canonical_figure_id)

        if raw_asset_id is None:
            unresolved_source_ids.add(candidate.source_element_id)
            warning_codes.append("PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED")
            issues.append(
                _issue(
                    code="PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED",
                    message="A picture classification could not be linked reliably to a retained raw visual asset.",
                    page_number=candidate.page_number,
                    related_ids=related_ids,
                    evidence={
                        "bbox": candidate.bbox.as_list() if candidate.bbox else None,
                        "source_element_id": candidate.source_element_id,
                        "ambiguous_asset_link": ambiguous_asset,
                        "best_link_confidence": link_confidence,
                    },
                    dimension="citation",
                    remediation="Inspect the source-page crop and raw visual-asset provenance.",
                )
            )

        top_prediction = candidate.predictions[0]
        if top_prediction.confidence < minimum_confidence:
            warning_codes.append("PICTURE_CLASSIFICATION_LOW_CONFIDENCE")
            issues.append(
                _issue(
                    code="PICTURE_CLASSIFICATION_LOW_CONFIDENCE",
                    message="The highest-scoring picture classification is below the configured confidence threshold.",
                    page_number=candidate.page_number,
                    related_ids=related_ids,
                    evidence={
                        "classification_label": top_prediction.classification_label,
                        "confidence": top_prediction.confidence,
                        "threshold": minimum_confidence,
                    },
                    dimension="citation",
                    remediation="Treat the classification as advisory and inspect the original visual.",
                )
            )

        prediction_conflict = (
            len(candidate.predictions) > 1
            and candidate.predictions[0].classification_label.casefold()
            != candidate.predictions[1].classification_label.casefold()
            and candidate.predictions[0].confidence - candidate.predictions[1].confidence
            < conflict_margin
        )
        if prediction_conflict or ambiguous_asset or ambiguous_figure:
            warning_codes.append("PICTURE_CLASSIFICATION_CONFLICT")
            issues.append(
                _issue(
                    code="PICTURE_CLASSIFICATION_CONFLICT",
                    message="Picture classification or provenance has competing similarly plausible interpretations.",
                    page_number=candidate.page_number,
                    related_ids=related_ids,
                    evidence={
                        "predictions": [
                            prediction.model_dump(mode="json")
                            for prediction in candidate.predictions[:2]
                        ],
                        "ambiguous_asset_link": ambiguous_asset,
                        "ambiguous_figure_link": ambiguous_figure,
                        "conflict_margin": conflict_margin,
                    },
                    dimension="citation",
                    remediation="Inspect classification scores, visual overlays, and canonical membership.",
                )
            )

        records.append(
            PictureClassificationRecord(
                classification_id=classification_id,
                page_number=candidate.page_number,
                bbox=candidate.bbox,
                source_element_id=candidate.source_element_id,
                source_provenance=list(candidate.source_provenance),
                picture_classifications=list(candidate.predictions),
                raw_asset_id=raw_asset_id,
                raw_asset_link_method=raw_asset_link_method,
                canonical_figure_id=canonical_figure_id,
                canonical_figure_link_method=canonical_figure_link_method,
                link_confidence=link_confidence,
                provenance_resolved=raw_asset_id is not None,
                unresolved_reason=(
                    "multiple_raw_assets_match"
                    if ambiguous_asset
                    else "raw_visual_asset_not_found"
                    if raw_asset_id is None
                    else "multiple_canonical_figures_reference_raw_asset"
                    if ambiguous_figure
                    else None
                ),
                warnings=sorted(set(warning_codes)),
            )
        )

    issues.sort(
        key=lambda issue: (
            issue.page_number or 0,
            issue.code,
            tuple(issue.related_ids),
        )
    )
    return PictureClassificationLayerResult(
        records=tuple(records),
        issues=tuple(issues),
        detected_picture_count=detected,
        classified_picture_count=classified,
        unresolved_picture_classification_count=len(unresolved_source_ids),
        prediction_count=prediction_count,
    )
