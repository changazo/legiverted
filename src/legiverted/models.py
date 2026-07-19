from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class OCRConfig(BaseModel):
    enabled: bool = True
    mode: Literal["never", "auto", "always"] = "auto"
    languages: list[str] = Field(default_factory=lambda: ["eng"])
    min_chars_per_page: int = 30
    max_low_text_page_ratio: float = 0.20


class DoclingConfig(BaseModel):
    enabled: bool = True
    required: bool = False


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
    ocr: OCRConfig = Field(default_factory=OCRConfig)
    docling: DoclingConfig = Field(default_factory=DoclingConfig)
    grobid: GrobidConfig = Field(default_factory=GrobidConfig)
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


class TextBlock(BaseModel):
    block_id: str
    page_number: int
    block_index: int
    bbox: BoundingBox
    block_type: Literal["text", "image"] = "text"
    text: str = ""
    lines: list[TextLine] = Field(default_factory=list)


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
    context: dict[str, Any] = Field(default_factory=dict)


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

    schema_version: str = "1.0"
    pipeline_name: str = "legiverted"
    pipeline_version: str
    document_id: str
    input_sha256: str
    source_file_name: str
    source_path_at_processing_time: str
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
    qa_error_count: int
    qa_warning_count: int
    primary_corpus: str
    source_pdf: str


class ProcessResult(BaseModel):
    ok: bool
    document_id: str | None = None
    output_dir: str | None = None
    manifest: str | None = None
    primary_corpus: str | None = None
    page_count: int | None = None
    warning_count: int = 0
    error: str | None = None
    exit_code: int = 0


class RuntimePaths(BaseModel):
    root: Path
    source: Path
    corpus: Path
    pages: Path
    pages_raw: Path
    page_images: Path
    figures: Path
    tables: Path
    structured: Path
    chunks: Path
    extractors: Path
    qa: Path
    visual_overlays: Path
    logs: Path
