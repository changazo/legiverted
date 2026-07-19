from __future__ import annotations

from pathlib import Path

from legiverted.models import PageRecord


def page_start_marker(document_id: str, page: PageRecord) -> str:
    printed = page.printed_page_label.value if page.printed_page_label else "null"
    pdf_label = page.pdf_page_label if page.pdf_page_label is not None else "null"
    confidence = (
        f"{page.printed_page_label.confidence:.3f}" if page.printed_page_label else "null"
    )
    return (
        "<<<PDF_PAGE_START\n"
        f"document_id={document_id}\n"
        f"pdf_page_index={page.page_index}\n"
        f"pdf_page_number={page.page_number}\n"
        f"pdf_page_label={pdf_label}\n"
        f"printed_page_label={printed}\n"
        f"printed_page_label_confidence={confidence}\n"
        f"extraction_source={page.extraction_source}\n"
        ">>>"
    )


def page_end_marker(document_id: str, page: PageRecord) -> str:
    printed = page.printed_page_label.value if page.printed_page_label else "null"
    return (
        "<<<PDF_PAGE_END\n"
        f"document_id={document_id}\n"
        f"pdf_page_number={page.page_number}\n"
        f"printed_page_label={printed}\n"
        ">>>"
    )


def render_page(document_id: str, page: PageRecord, *, markdown: bool = False) -> str:
    parts = [page_start_marker(document_id, page), ""]
    for block in page.blocks:
        if block.block_type != "text" or not block.text.strip():
            continue
        if markdown:
            parts.append(f"<!-- {block.block_id} bbox={block.bbox.as_list()} -->")
        else:
            parts.append(f"[{block.block_id} bbox={block.bbox.as_list()}]")
        parts.append(block.text.strip())
        parts.append("")
    if len(parts) == 2 and page.normalized_text:
        parts.append(page.normalized_text)
        parts.append("")
    parts.append(page_end_marker(document_id, page))
    return "\n".join(parts).strip() + "\n"


def write_corpora(
    document_id: str,
    pages: list[PageRecord],
    corpus_dir: Path,
    pages_dir: Path,
    pages_raw_dir: Path,
    *,
    write_page_markdown: bool,
    write_raw_pages: bool,
) -> tuple[Path, Path]:
    text_path = corpus_dir / "agent_corpus_page_bounded.txt"
    markdown_path = corpus_dir / "agent_corpus_page_bounded.md"

    text_sections = [render_page(document_id, page, markdown=False) for page in pages]
    markdown_sections = [render_page(document_id, page, markdown=True) for page in pages]
    text_path.write_text("\n\n".join(text_sections), encoding="utf-8", newline="\n")
    markdown_path.write_text("\n\n".join(markdown_sections), encoding="utf-8", newline="\n")

    for page in pages:
        if write_page_markdown:
            (pages_dir / f"page_{page.page_number:04d}.md").write_text(
                render_page(document_id, page, markdown=True), encoding="utf-8", newline="\n"
            )
        if write_raw_pages:
            (pages_raw_dir / f"page_{page.page_number:04d}.txt").write_text(
                page.raw_text, encoding="utf-8", newline="\n"
            )
    return text_path, markdown_path
