from __future__ import annotations

import importlib.util
from pathlib import Path

from legiverted.exceptions import DependencyUnavailableError, ProcessingError
from legiverted.models import OCRConfig, ToolStatus


def ocr_available() -> bool:
    return importlib.util.find_spec("ocrmypdf") is not None


def should_run_ocr(character_counts: list[int], config: OCRConfig) -> tuple[bool, str]:
    if not config.enabled or config.mode == "never":
        return False, "disabled by configuration"
    if config.mode == "always":
        return True, "forced by configuration"
    if not character_counts:
        return True, "no pages were detected"
    low_text_pages = sum(count < config.min_chars_per_page for count in character_counts)
    ratio = low_text_pages / len(character_counts)
    if ratio > config.max_low_text_page_ratio:
        return (
            True,
            f"{ratio:.1%} of pages contain fewer than {config.min_chars_per_page} characters",
        )
    return False, f"native text layer is sufficient ({ratio:.1%} low-text pages)"


def run_ocr(
    input_pdf: Path,
    output_pdf: Path,
    config: OCRConfig,
    *,
    required: bool,
) -> ToolStatus:
    available = ocr_available()
    status = ToolStatus(
        name="ocrmypdf",
        enabled=config.enabled,
        available=available,
        required=required,
    )
    if not available:
        status.detail = "OCRmyPDF Python package is not installed. Install legiverted[ocr] or run the full-install script."
        if required:
            raise DependencyUnavailableError(status.detail)
        return status

    try:
        import ocrmypdf

        status.version = str(getattr(ocrmypdf, "__version__", "unknown"))
        ocrmypdf.ocr(
            input_pdf,
            output_pdf,
            language=config.languages,
            skip_text=True,
            deskew=False,
            optimize=0,
            progress_bar=False,
        )
        status.executed = True
        status.detail = "Created an OCR-enriched derivative; original.pdf was not modified."
    except Exception as exc:
        status.detail = f"OCR failed: {exc}"
        if required:
            raise ProcessingError(status.detail) from exc
    return status
