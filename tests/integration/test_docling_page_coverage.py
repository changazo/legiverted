from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from legiverted.extract.docling_extractor import docling_available, run_docling_detailed


def _make_long_pdf(path: Path, page_count: int = 17) -> None:
    document = pymupdf.open()
    for page_number in range(1, page_count + 1):
        page = document.new_page(width=612, height=792)
        page.insert_text(
            (72, 100),
            f"Long Docling integration fixture — physical page {page_number}",
            fontsize=14,
        )
        page.insert_textbox(
            pymupdf.Rect(72, 140, 540, 650),
            f"This generated page has unique deterministic content number {page_number}. " * 4,
            fontsize=11,
        )
    document.save(path)
    document.close()


@pytest.mark.skipif(not docling_available(), reason="Docling optional integration is not installed")
def test_real_docling_provenance_covers_generated_seventeen_page_pdf(tmp_path: Path) -> None:
    source = tmp_path / "seventeen-pages.pdf"
    _make_long_pdf(source)

    result = run_docling_detailed(
        source,
        tmp_path / "extractor",
        tmp_path,
        tmp_path / "figures",
        tmp_path / "tables",
        enabled=True,
        required=True,
    )

    assert result.status.executed
    assert result.coverage is not None
    assert result.coverage["requested_range"] == [1, 17]
    assert result.coverage["pages_seen"] == list(range(1, 18))
    assert result.coverage["missing_pages"] == []
    assert result.coverage["coverage_ratio"] == 1.0
    assert result.coverage["conversion_status"] == "success"
