from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Self, TypeAlias

from pydantic import BaseModel, ConfigDict, Field, model_validator


class OCRConfig(BaseModel):
    enabled: bool = True
    mode: Literal["never", "auto", "always"] = "auto"
    languages: list[str] = Field(default_factory=lambda: ["eng"])
    min_chars_per_page: int = 30
    max_low_text_page_ratio: float = 0.20
    raster_regions: bool = True
    # Wide prompt/code screenshots can contain substantial text while using
    # only a thin horizontal band of the physical page.
    raster_min_area_ratio: float = 0.05
    raster_max_overlapping_native_chars: int = 160
    raster_min_pixel_area: int = 90_000
    raster_min_confidence: float = 60.0
    raster_psm: int = 6


class DoclingConfig(BaseModel):
    enabled: bool = True
    required: bool = False


class SemanticConfig(BaseModel):
    enabled: bool = True
    prefer_docling: bool = True
    exclude_furniture: bool = True
    minimum_reliable_confidence: float = 0.65


class GrobidConfig(BaseModel):
    enabled: bool = False
    required: bool = False
    url: str = "http://localhost:8070"
    timeout_seconds: int = 300
    consolidate_header: int = 0
    consolidate_citations: int = 0


class NormalizationConfig(BaseModel):
    unicode_form: Literal["NFC", "NFKC", "NFD", "NFKD"] = "NFC"
    replace_nonbreaking_spaces: bool = True
    remove_control_characters: bool = True
    dehyphenate_within_page: bool = False


class QAConfig(BaseModel):
    fail_on_error: bool = True
    warn_on_empty_page: bool = True
    replacement_character_threshold: int = 5


class PipelineConfig(BaseModel):
    profile: str = "standard"
    render_pages: bool = True
    render_dpi: int = 200
    extract_embedded_images: bool = True
    write_raw_pages: bool = True
    write_page_markdown: bool = True
    write_blocks: bool = True
    chunk_max_chars: int = 4500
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
    "footnote",
    "header",
    "footer",
    "page_number",
    "sidebar",
    "stamp",
    "unknown",
]

SemanticOrderSource: TypeAlias = Literal[
    "docling", "geometric_fallback", "native_single_column", "ocr_region"
]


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
    semantic_order_confidence: float | None = None
    semantic_block_ids: list[str] = Field(default_factory=list)
    excluded_furniture_block_ids: list[str] = Field(default_factory=list)
    character_count: int
    blocks: list[TextBlock] = Field(default_factory=list)
    embedded_image_ids: list[str] = Field(default_factory=list)
    page_image_path: str | None = None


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
    text: str
    character_count: int
    source_char_ranges: list[dict[str, int | str]] = Field(default_factory=list)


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
    severity: Literal["warning", "error"]
    code: str
    message: str
    page_number: int | None = None
    related_ids: list[str] = Field(default_factory=list)
    evidence: dict[str, Any] = Field(default_factory=dict)
    suggested_remediation: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)


class QualitySummary(BaseModel):
    structurally_valid: bool
    extraction_complete: bool
    semantic_order_reliable: bool
    citation_ready: bool


class DoclingCoverage(BaseModel):
    requested_pages: list[int] = Field(default_factory=list)
    requested_range: list[int] = Field(default_factory=list)
    pages_seen: list[int] = Field(default_factory=list)
    missing_pages: list[int] = Field(default_factory=list)
    coverage_ratio: float = 0.0
    complete: bool = False
    version: str | None = None
    configuration: dict[str, Any] = Field(default_factory=dict)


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
    ocr_region_ids: list[str] = Field(default_factory=list)
    excluded_from_chunks: bool = False
    paragraph_id: str | None = None
    continues_from_previous_page: bool = False
    continues_to_next_page: bool = False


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
    image_path: str | None = None
    low_confidence: bool = False


class CanonicalFigureRecord(BaseModel):
    figure_id: str
    page_number: int
    figure_number: str | None = None
    caption: str | None = None
    asset_ids: list[str] = Field(default_factory=list)
    source_extractors: list[str] = Field(default_factory=list)
    bboxes: list[BoundingBox] = Field(default_factory=list)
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


class ToolStatus(BaseModel):
    name: str
    enabled: bool
    available: bool
    executed: bool = False
    required: bool = False
    version: str | None = None
    detail: str | None = None


class ProcessingManifest(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    schema_version: str = "2.0"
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
    canonical_figure_count: int = 0
    canonical_table_count: int = 0
    qa_error_count: int
    qa_warning_count: int
    primary_corpus: str
    exact_corpus: str
    semantic_corpus: str
    source_pdf: str
    docling_coverage: DoclingCoverage | None = None
    quality: QualitySummary


class ProcessResult(BaseModel):
    schema_version: Literal["2.0"] = "2.0"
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
