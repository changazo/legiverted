from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal, Self, TypeAlias

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictConfigModel(BaseModel):
    """Configuration records reject misspelled or unsupported keys."""

    model_config = ConfigDict(extra="forbid")


class OCRConfig(StrictConfigModel):
    enabled: bool = True
    mode: Literal["never", "auto", "always"] = "auto"
    languages: list[str] = Field(default_factory=lambda: ["eng"], min_length=1)
    min_chars_per_page: int = Field(default=30, ge=0)
    max_low_text_page_ratio: float = Field(default=0.20, ge=0.0, le=1.0)
    raster_regions: bool = True
    # Wide prompt/code screenshots can contain substantial text while using
    # only a thin horizontal band of the physical page.
    raster_min_area_ratio: float = Field(default=0.05, ge=0.0, le=1.0)
    raster_max_overlapping_native_chars: int = Field(default=160, ge=0)
    raster_min_pixel_area: int = Field(default=90_000, ge=1)
    raster_min_confidence: float = Field(default=60.0, ge=0.0, le=100.0)
    raster_psm: int = Field(default=6, ge=0, le=13)
    preprocess: bool = True
    preprocess_scale: float = Field(default=1.5, ge=1.0, le=4.0)
    preprocess_autocontrast: bool = True
    preprocess_sharpen: bool = True
    keep_word_boxes: bool = True
    cache_enabled: bool = True


class DoclingConfig(StrictConfigModel):
    enabled: bool = True
    required: bool = False
    page_batch_size: int = Field(default=1, ge=1, le=100)
    cache_enabled: bool = True
    classify_pictures: bool = False
    picture_images_scale: float = Field(default=2.0, ge=0.5, le=4.0)


class SemanticConfig(StrictConfigModel):
    enabled: bool = True
    prefer_docling: bool = True
    exclude_furniture: bool = True
    minimum_docling_mapping_ratio: float = Field(default=0.65, ge=0.0, le=1.0)
    minimum_block_order_confidence: float = Field(default=0.65, ge=0.0, le=1.0)
    minimum_page_order_confidence: float = Field(default=0.65, ge=0.0, le=1.0)
    include_figure_text_in_chunks: bool = False
    include_raster_text_in_chunks: bool = True
    cross_page_assemblies: bool = True
    minimum_continuation_confidence: float = Field(default=0.72, ge=0.0, le=1.0)


class GrobidConfig(StrictConfigModel):
    enabled: bool = False
    required: bool = False
    url: str = "http://localhost:8070"
    timeout_seconds: int = Field(default=300, ge=1, le=3600)
    consolidate_header: int = Field(default=0, ge=0, le=2)
    consolidate_citations: int = Field(default=0, ge=0, le=2)


class NormalizationConfig(StrictConfigModel):
    unicode_form: Literal["NFC", "NFKC", "NFD", "NFKD"] = "NFC"
    replace_nonbreaking_spaces: bool = True
    remove_control_characters: bool = True
    dehyphenate_within_page: bool = False


class QAConfig(StrictConfigModel):
    fail_on_error: bool = True
    warn_on_empty_page: bool = True
    replacement_character_threshold: int = Field(default=5, ge=0)
    minimum_page_order_confidence: float = Field(default=0.65, ge=0.0, le=1.0)
    require_complete_provenance: bool = True


class PipelineConfig(StrictConfigModel):
    profile: str = "standard"
    render_pages: bool = True
    render_dpi: int = Field(default=200, ge=72, le=600)
    extract_embedded_images: bool = True
    write_raw_pages: bool = True
    write_page_markdown: bool = True
    write_blocks: bool = True
    chunk_max_chars: int = Field(default=4500, ge=256, le=100_000)
    record_absolute_paths: bool = False
    ocr: OCRConfig = Field(default_factory=OCRConfig)
    docling: DoclingConfig = Field(default_factory=DoclingConfig)
    grobid: GrobidConfig = Field(default_factory=GrobidConfig)
    semantic: SemanticConfig = Field(default_factory=SemanticConfig)
    normalization: NormalizationConfig = Field(default_factory=NormalizationConfig)
    qa: QAConfig = Field(default_factory=QAConfig)


class BoundingBox(BaseModel):
    x0: float
    y0: float
    x1: float
    y1: float

    def as_list(self) -> list[float]:
        return [self.x0, self.y0, self.x1, self.y1]


class TextSpan(BaseModel):
    text: str
    bbox: BoundingBox
    font: str | None = None
    size: float | None = None
    flags: int | None = None
    color: int | None = None


class TextLine(BaseModel):
    bbox: BoundingBox
    text: str
    spans: list[TextSpan] = Field(default_factory=list)


BlockRole: TypeAlias = Literal[
    "title",
    "author",
    "byline",
    "affiliation",
    "abstract",
    "heading",
    "body",
    "list",
    "caption",
    "table_text",
    "figure_text",
    "raster_text",
    "equation",
    "footnote",
    "header",
    "footer",
    "page_number",
    "sidebar",
    "stamp",
    "advertisement",
    "unknown",
]

SemanticOrderSource: TypeAlias = Literal[
    "docling", "geometric_fallback", "native_single_column", "ocr_region"
]

QualityScope: TypeAlias = Literal["document", "page", "chunk"]
QualityDimension: TypeAlias = Literal[
    "structural", "completeness", "semantic", "citation", "privacy"
]


class QualityState(BaseModel):
    structurally_valid: bool
    extraction_complete: bool
    semantic_order_reliable: bool
    citation_ready: bool


class ScopedQualityAssessment(QualityState):
    assessment_id: str
    scope: QualityScope
    page_number: int | None = None
    chunk_id: str | None = None
    issue_ids: list[str] = Field(default_factory=list)
    issue_codes: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)


class TextBlock(BaseModel):
    block_id: str
    page_number: int
    block_index: int
    bbox: BoundingBox
    block_type: Literal["text", "image"] = "text"
    text: str = ""
    lines: list[TextLine] = Field(default_factory=list)
    physical_order_index: int | None = None
    semantic_order_index: int | None = None
    semantic_order_source: SemanticOrderSource | None = None
    semantic_order_confidence: float | None = None
    role: BlockRole = "unknown"
    role_confidence: float = 0.0
    excluded_from_semantic: bool = False
    docling_element_ids: list[str] = Field(default_factory=list)


class PrintedPageLabel(BaseModel):
    value: str
    source: Literal["detected_header", "detected_footer"]
    bbox: BoundingBox | None = None
    confidence: float = 0.0


class PageRecord(BaseModel):
    page_index: int
    page_number: int
    pdf_page_label: str | None = None
    printed_page_label: PrintedPageLabel | None = None
    width: float
    height: float
    rotation: int = 0
    extraction_source: Literal["native", "ocr_enriched"] = "native"
    raw_text: str
    normalized_text: str
    semantic_text: str = ""
    semantic_order_source: SemanticOrderSource | None = None
    semantic_order_sources: list[SemanticOrderSource] = Field(default_factory=list)
    semantic_order_confidence: float | None = None
    semantic_block_ids: list[str] = Field(default_factory=list)
    semantic_mapping_ids: list[str] = Field(default_factory=list)
    order_diagnostic_ids: list[str] = Field(default_factory=list)
    excluded_furniture_block_ids: list[str] = Field(default_factory=list)
    character_count: int
    blocks: list[TextBlock] = Field(default_factory=list)
    embedded_image_ids: list[str] = Field(default_factory=list)
    page_image_path: str | None = None
    quality: ScopedQualityAssessment | None = None


class EmbeddedImageRecord(BaseModel):
    image_id: str
    sha256: str
    extension: str
    width: int
    height: int
    page_numbers: list[int]
    bboxes_by_page: dict[str, list[list[float]]] = Field(default_factory=dict)
    path: str
    inferred_caption: str | None = None


class ChunkRecord(BaseModel):
    chunk_id: str
    document_id: str
    page_number: int
    pdf_page_label: str | None = None
    printed_page_label: str | None = None
    block_ids: list[str]
    semantic_block_ids: list[str] = Field(default_factory=list)
    block_bboxes: dict[str, list[float]] = Field(default_factory=dict)
    omitted_block_ids: list[str] = Field(default_factory=list)
    ocr_region_ids: list[str] = Field(default_factory=list)
    semantic_order_sources: list[SemanticOrderSource] = Field(default_factory=list)
    semantic_order_confidence: float | None = None
    paragraph_ids: list[str] = Field(default_factory=list)
    text: str
    character_count: int
    source_char_ranges: list[dict[str, int | str]] = Field(default_factory=list)
    quality: ScopedQualityAssessment | None = None


class PDFInspection(BaseModel):
    source_path: str
    file_name: str
    sha256: str
    size_bytes: int
    page_count: int
    page_labels: list[str | None]
    metadata: dict[str, Any] = Field(default_factory=dict)
    encrypted: bool = False


class QAIssue(BaseModel):
    issue_id: str = ""
    severity: Literal["warning", "error"]
    code: str
    message: str
    dimension: QualityDimension = "semantic"
    scope: QualityScope | None = None
    page_number: int | None = None
    chunk_id: str | None = None
    related_ids: list[str] = Field(default_factory=list)
    evidence: dict[str, Any] = Field(default_factory=dict)
    suggested_remediation: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def populate_identity_and_scope(self) -> Self:
        if self.scope is None:
            self.scope = "chunk" if self.chunk_id else "page" if self.page_number else "document"
        if not self.issue_id:
            seed = "|".join(
                [
                    self.code,
                    str(self.page_number or ""),
                    self.chunk_id or "",
                    *sorted(self.related_ids),
                    self.message,
                ]
            )
            self.issue_id = f"QA-{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:16]}"
        return self


class QualitySummary(QualityState):
    issue_ids: list[str] = Field(default_factory=list)
    issue_codes: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)


class DoclingCoverage(BaseModel):
    schema_version: Literal["3.0"] = "3.0"
    physical_page_count: int = 0
    requested_pages: list[int] = Field(default_factory=list)
    requested_range: list[int] = Field(default_factory=list)
    requested_page_count: int = 0
    pages_seen: list[int] = Field(default_factory=list)
    missing_pages: list[int] = Field(default_factory=list)
    unexpected_pages: list[int] = Field(default_factory=list)
    coverage_ratio: float = 0.0
    page_coverage_complete: bool = False
    complete: bool = False
    provenance_item_count: int = 0
    conversion_status: str = "unknown"
    version: str | None = None
    configuration: dict[str, Any] = Field(default_factory=dict)
    enrichment_status: dict[str, Any] = Field(default_factory=dict)
    enrichments_complete: bool = True
    batch_results: list[dict[str, Any]] = Field(default_factory=list)
    reliable_pages: list[int] = Field(default_factory=list)
    unreliable_pages: list[int] = Field(default_factory=list)
    cache_key: str | None = None
    cache_hit: bool = False
    error: str | None = None


class SemanticBlockRecord(BaseModel):
    semantic_block_id: str
    page_number: int
    semantic_order_index: int
    semantic_order_source: SemanticOrderSource
    semantic_order_confidence: float
    physical_order_index: int | None = None
    role: BlockRole = "unknown"
    role_confidence: float = 0.0
    text: str
    evidence_block_ids: list[str] = Field(default_factory=list)
    evidence_bboxes: list[BoundingBox] = Field(default_factory=list)
    docling_element_ids: list[str] = Field(default_factory=list)
    semantic_mapping_ids: list[str] = Field(default_factory=list)
    ocr_region_ids: list[str] = Field(default_factory=list)
    canonical_figure_ids: list[str] = Field(default_factory=list)
    canonical_table_ids: list[str] = Field(default_factory=list)
    excluded_from_chunks: bool = False
    paragraph_id: str | None = None
    continues_from_previous_page: bool = False
    continues_to_next_page: bool = False
    continuation_confidence: float | None = None
    continuation_source: str | None = None
    continuation_signals: list[str] = Field(default_factory=list)


class OCRWordRecord(BaseModel):
    text: str
    confidence: float | None = None
    bbox: BoundingBox


class OCRRegionRecord(BaseModel):
    region_id: str
    page_number: int
    bbox: BoundingBox
    source: Literal["embedded_image", "page_render"]
    source_asset_ids: list[str] = Field(default_factory=list)
    image_area_ratio: float
    overlapping_native_chars: int
    risk_score: float
    screenshot_like: bool
    ocr_attempted: bool = False
    ocr_succeeded: bool = False
    text: str = ""
    engine: str | None = None
    engine_version: str | None = None
    languages: list[str] = Field(default_factory=list)
    confidence: float | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    words: list[OCRWordRecord] = Field(default_factory=list)
    image_path: str | None = None
    low_confidence: bool = False
    cache_key: str | None = None
    cache_hit: bool = False
    source_image_sha256: str | None = None
    preprocessing: dict[str, Any] = Field(default_factory=dict)


class SemanticMappingRecord(BaseModel):
    mapping_id: str
    page_number: int
    relation: Literal[
        "one_to_one",
        "one_to_many",
        "many_to_one",
        "unresolved_native",
        "unresolved_docling",
    ]
    status: Literal["matched", "unresolved", "rejected"]
    evidence_block_ids: list[str] = Field(default_factory=list)
    docling_element_ids: list[str] = Field(default_factory=list)
    text_score: float = 0.0
    bbox_score: float = 0.0
    role_score: float = 0.0
    sequence_score: float = 0.0
    total_score: float = 0.0
    confidence: float = 0.0
    reason: str | None = None


class OrderDiagnosticRecord(BaseModel):
    diagnostic_id: str
    page_number: int
    code: str
    region_id: str | None = None
    column_id: str | None = None
    from_semantic_block_id: str | None = None
    to_semantic_block_id: str | None = None
    observed_transition: str | None = None
    expected_transition: str | None = None
    related_mapping_ids: list[str] = Field(default_factory=list)
    confidence: float = 0.0
    reason: str


class ParagraphSegmentRecord(BaseModel):
    page_number: int
    semantic_block_id: str
    evidence_block_ids: list[str] = Field(default_factory=list)
    bboxes: list[BoundingBox] = Field(default_factory=list)
    text: str
    source_char_start: int = 0
    source_char_end: int = 0


class ParagraphAssemblyRecord(BaseModel):
    paragraph_id: str
    page_numbers: list[int]
    segments: list[ParagraphSegmentRecord]
    text: str
    confidence: float
    source: str = "deterministic_cross_page"
    signals: list[str] = Field(default_factory=list)
    transformations: list[str] = Field(default_factory=list)


class NoteRecord(BaseModel):
    note_id: str
    note_class: Literal[
        "affiliation",
        "author_note",
        "correspondence",
        "equal_contribution",
        "scholarly_footnote",
        "endnote",
        "unknown",
    ]
    text: str
    marker: str | None = None
    page_number: int | None = None
    bbox: BoundingBox | None = None
    anchor_semantic_block_id: str | None = None
    evidence_block_ids: list[str] = Field(default_factory=list)
    grobid_element_ids: list[str] = Field(default_factory=list)
    source: Literal["grobid", "native", "reconciled"] = "reconciled"
    confidence: float = 0.0
    unresolved_reason: str | None = None


class VectorVisualRecord(BaseModel):
    vector_visual_id: str
    page_number: int
    bbox: BoundingBox
    drawing_indices: list[int] = Field(default_factory=list)
    drawing_count: int = 0
    primitive_count: int
    page_area_ratio: float
    text_line_overlap_count: int = 0
    rotated_text_overlap_count: int = 0
    rotated_text_overlap_ratio: float = 0.0
    confidence: float = 0.0
    risk_flags: list[str] = Field(default_factory=list)
    source: Literal["pymupdf_vector_drawings"] = "pymupdf_vector_drawings"


class CanonicalFigureRecord(BaseModel):
    figure_id: str
    page_number: int
    figure_number: str | None = None
    caption: str | None = None
    asset_ids: list[str] = Field(default_factory=list)
    source_extractors: list[str] = Field(default_factory=list)
    bboxes: list[BoundingBox] = Field(default_factory=list)
    panel_count: int = 1
    is_multi_panel: bool = False
    confidence: float = 0.0
    warnings: list[str] = Field(default_factory=list)


class CanonicalTableRecord(BaseModel):
    table_id: str
    page_number: int
    caption: str | None = None
    bbox: BoundingBox | None = None
    source_extractors: list[str] = Field(default_factory=list)
    cells: list[list[str]] = Field(default_factory=list)
    json_path: str | None = None
    markdown_path: str | None = None
    csv_path: str | None = None
    html_path: str | None = None
    crop_path: str | None = None
    confidence: float = 0.0
    warnings: list[str] = Field(default_factory=list)


class PictureClassificationPredictionRecord(BaseModel):
    classification_label: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    classifier_id: str | None = None


class PictureClassificationProvenanceRecord(BaseModel):
    page_number: int = Field(ge=1)
    bbox: BoundingBox | None = None
    coordinate_origin: Literal["TOPLEFT_PHYSICAL"]
    docling_bbox: BoundingBox | None = None
    docling_coordinate_origin: str | None = None
    docling_charspan: (
        tuple[
            Annotated[int, Field(ge=0)],
            Annotated[int, Field(ge=0)],
        ]
        | None
    ) = None

    @model_validator(mode="after")
    def validate_docling_charspan(self) -> Self:
        if (
            self.docling_charspan is not None
            and self.docling_charspan[1] < self.docling_charspan[0]
        ):
            raise ValueError("docling_charspan end must be greater than or equal to its start")
        return self


class PictureClassificationRecord(BaseModel):
    """Local Docling picture metadata linked to retained visual assets."""

    schema_version: Literal["3.0"] = "3.0"
    classification_id: str = Field(pattern=r"^PICCLS-P[0-9]{4}-[0-9]{4}$")
    page_number: int = Field(ge=1)
    bbox: BoundingBox | None = None
    source_extractor: Literal["docling"] = "docling"
    source_element_id: str = Field(min_length=1)
    source_provenance: list[PictureClassificationProvenanceRecord] = Field(min_length=1)
    picture_classifications: list[PictureClassificationPredictionRecord] = Field(min_length=1)
    raw_asset_id: str | None = None
    raw_asset_link_method: str = "unresolved"
    canonical_figure_id: str | None = None
    canonical_figure_link_method: str = "not_linked"
    link_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    provenance_resolved: bool = False
    unresolved_reason: str | None = None
    warnings: list[str] = Field(default_factory=list)


class ToolStatus(BaseModel):
    name: str
    enabled: bool
    available: bool
    executed: bool = False
    required: bool = False
    version: str | None = None
    detail: str | None = None


class ArtifactRecord(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    path: str
    media_type: str
    schema_ref: str | None = Field(default=None, alias="schema", serialization_alias="schema")
    record_count: int | None = None
    sha256: str


class ArtifactRegistry(BaseModel):
    schema_version: Literal["3.0"] = "3.0"
    artifacts: list[ArtifactRecord]


class ProcessingManifest(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    schema_version: Literal["3.0"] = "3.0"
    pipeline_name: str = "legiverted"
    pipeline_version: str
    document_id: str
    input_sha256: str
    source_file_name: str
    source_path_at_processing_time: str | None = None
    output_directory: str
    profile: str
    command: list[str]
    started_at_utc: datetime
    completed_at_utc: datetime
    python_version: str
    platform: str
    git_commit: str | None = None
    config: dict[str, Any]
    tools: list[ToolStatus]
    page_count: int
    block_count: int
    chunk_count: int
    figure_count: int
    visual_asset_count: int = 0
    vector_visual_count: int = 0
    canonical_figure_count: int = 0
    canonical_table_count: int = 0
    classified_picture_count: int = 0
    unresolved_picture_classification_count: int = 0
    semantic_mapping_count: int = 0
    order_diagnostic_count: int = 0
    paragraph_assembly_count: int = 0
    note_count: int = 0
    quality_assessment_count: int = 0
    qa_error_count: int
    qa_warning_count: int
    primary_corpus: str
    exact_corpus: str
    semantic_corpus: str
    semantic_mappings: str = "structured/semantic_mappings.jsonl"
    order_diagnostics: str = "structured/order_diagnostics.jsonl"
    paragraph_assemblies: str = "structured/paragraph_assemblies.jsonl"
    notes: str = "structured/notes.jsonl"
    picture_classifications: str = "structured/picture_classifications.jsonl"
    quality_assessments: str = "qa/quality_assessments.jsonl"
    artifact_registry: str = "artifact_registry.json"
    source_pdf: str
    docling_coverage: DoclingCoverage | None = None
    quality: QualitySummary


class ProcessResult(BaseModel):
    schema_version: Literal["3.0"] = "3.0"
    ok: bool
    document_id: str | None = None
    output_dir: str | None = None
    manifest: str | None = None
    primary_corpus: str | None = None
    page_count: int | None = None
    warning_count: int = 0
    structurally_valid: bool | None = None
    extraction_complete: bool | None = None
    semantic_order_reliable: bool | None = None
    citation_ready: bool | None = None
    error: str | None = None
    exit_code: int = 0

    @model_validator(mode="after")
    def quality_readiness_matches_ok(self) -> Self:
        """Prevent a successful result from contradicting citation readiness.

        Failures raised before QA has run legitimately have no readiness value,
        but they must still report ``ok=false``.
        """

        if self.citation_ready is None:
            if self.ok:
                raise ValueError("ok must be false when citation_ready is unavailable")
            return self
        if self.ok != self.citation_ready:
            raise ValueError("ok must equal citation_ready when quality is available")
        return self


class RuntimePaths(BaseModel):
    root: Path
    source: Path
    corpus: Path
    pages: Path
    pages_raw: Path
    pages_semantic: Path
    page_images: Path
    figures: Path
    tables: Path
    structured: Path
    chunks: Path
    extractors: Path
    qa: Path
    visual_overlays: Path
    ocr_regions: Path
    canonical_figures: Path
    canonical_tables: Path
    logs: Path
