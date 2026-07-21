from __future__ import annotations

from pathlib import Path

from legiverted.models import PageRecord, SemanticBlockRecord


def page_start_marker(document_id: str, page: PageRecord) -> str:
    printed = page.printed_page_label.value if page.printed_page_label else "null"
    pdf_label = page.pdf_page_label if page.pdf_page_label is not None else "null"
    confidence = f"{page.printed_page_label.confidence:.3f}" if page.printed_page_label else "null"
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


def render_page(
    document_id: str,
    page: PageRecord,
    *,
    markdown: bool = False,
    semantic_blocks: list[SemanticBlockRecord] | None = None,
    table_anchors: list[str] | None = None,
    figure_anchors: list[str] | None = None,
) -> str:
    parts = [page_start_marker(document_id, page), ""]
    if semantic_blocks is not None:
        for semantic_block in sorted(semantic_blocks, key=lambda item: item.semantic_order_index):
            if semantic_block.excluded_from_chunks or not semantic_block.text.strip():
                continue
            provenance = (
                f"evidence={semantic_block.evidence_block_ids} "
                f"bboxes={[bbox.as_list() for bbox in semantic_block.evidence_bboxes]} "
                f"order={semantic_block.semantic_order_index} "
                f"source={semantic_block.semantic_order_source} "
                f"confidence={semantic_block.semantic_order_confidence:.3f} "
                f"role={semantic_block.role}"
            )
            if markdown:
                parts.append(f"<!-- {semantic_block.semantic_block_id} {provenance} -->")
            else:
                parts.append(f"[{semantic_block.semantic_block_id} {provenance}]")
            parts.append(semantic_block.text.strip())
            parts.append("")
        for anchor in table_anchors or []:
            parts.append(anchor)
            parts.append("")
        for anchor in figure_anchors or []:
            parts.append(anchor)
            parts.append("")
    else:
        for native_block in sorted(
            page.blocks,
            key=lambda item: (
                item.physical_order_index
                if item.physical_order_index is not None
                else item.block_index
            ),
        ):
            if native_block.block_type != "text" or not native_block.text.strip():
                continue
            if markdown:
                parts.append(
                    f"<!-- {native_block.block_id} bbox={native_block.bbox.as_list()} "
                    f"physical_order={native_block.physical_order_index} -->"
                )
            else:
                parts.append(
                    f"[{native_block.block_id} bbox={native_block.bbox.as_list()} "
                    f"physical_order={native_block.physical_order_index}]"
                )
            parts.append(native_block.text.strip())
            parts.append("")
    fallback_text = page.semantic_text if semantic_blocks is not None else page.normalized_text
    if len(parts) == 2 and fallback_text:
        parts.append(fallback_text)
        parts.append("")
    parts.append(page_end_marker(document_id, page))
    return "\n".join(parts).strip() + "\n"


def write_corpora(
    document_id: str,
    pages: list[PageRecord],
    corpus_dir: Path,
    pages_dir: Path,
    pages_raw_dir: Path,
    pages_semantic_dir: Path,
    *,
    semantic_blocks: list[SemanticBlockRecord],
    table_anchors_by_page: dict[int, list[str]] | None = None,
    figure_anchors_by_page: dict[int, list[str]] | None = None,
    write_page_markdown: bool,
    write_raw_pages: bool,
) -> tuple[Path, Path, Path]:
    text_path = corpus_dir / "agent_corpus_page_bounded.txt"
    markdown_path = corpus_dir / "agent_corpus_page_bounded.md"
    semantic_text_path = corpus_dir / "semantic_page_bounded.txt"
    semantic_markdown_path = corpus_dir / "semantic_page_bounded.md"
    exact_text_path = corpus_dir / "native_exact_page_bounded.txt"
    exact_markdown_path = corpus_dir / "native_exact_page_bounded.md"

    semantic_by_page: dict[int, list[SemanticBlockRecord]] = {}
    for block in semantic_blocks:
        semantic_by_page.setdefault(block.page_number, []).append(block)
    table_anchors_by_page = table_anchors_by_page or {}
    figure_anchors_by_page = figure_anchors_by_page or {}

    exact_text_sections = [render_page(document_id, page, markdown=False) for page in pages]
    exact_markdown_sections = [render_page(document_id, page, markdown=True) for page in pages]
    text_sections = [
        render_page(
            document_id,
            page,
            markdown=False,
            semantic_blocks=semantic_by_page.get(page.page_number, []),
            table_anchors=table_anchors_by_page.get(page.page_number, []),
            figure_anchors=figure_anchors_by_page.get(page.page_number, []),
        )
        for page in pages
    ]
    markdown_sections = [
        render_page(
            document_id,
            page,
            markdown=True,
            semantic_blocks=semantic_by_page.get(page.page_number, []),
            table_anchors=table_anchors_by_page.get(page.page_number, []),
            figure_anchors=figure_anchors_by_page.get(page.page_number, []),
        )
        for page in pages
    ]
    text_path.write_text("\n\n".join(text_sections), encoding="utf-8", newline="\n")
    markdown_path.write_text("\n\n".join(markdown_sections), encoding="utf-8", newline="\n")
    semantic_text_path.write_text("\n\n".join(text_sections), encoding="utf-8", newline="\n")
    semantic_markdown_path.write_text(
        "\n\n".join(markdown_sections), encoding="utf-8", newline="\n"
    )
    exact_text_path.write_text("\n\n".join(exact_text_sections), encoding="utf-8", newline="\n")
    exact_markdown_path.write_text(
        "\n\n".join(exact_markdown_sections), encoding="utf-8", newline="\n"
    )

    for page in pages:
        if write_page_markdown:
            (pages_dir / f"page_{page.page_number:04d}.md").write_text(
                render_page(
                    document_id,
                    page,
                    markdown=True,
                    semantic_blocks=semantic_by_page.get(page.page_number, []),
                    table_anchors=table_anchors_by_page.get(page.page_number, []),
                    figure_anchors=figure_anchors_by_page.get(page.page_number, []),
                ),
                encoding="utf-8",
                newline="\n",
            )
            (pages_semantic_dir / f"page_{page.page_number:04d}.md").write_text(
                render_page(
                    document_id,
                    page,
                    markdown=True,
                    semantic_blocks=semantic_by_page.get(page.page_number, []),
                    table_anchors=table_anchors_by_page.get(page.page_number, []),
                    figure_anchors=figure_anchors_by_page.get(page.page_number, []),
                ),
                encoding="utf-8",
                newline="\n",
            )
        if write_raw_pages:
            (pages_raw_dir / f"page_{page.page_number:04d}.txt").write_text(
                page.raw_text, encoding="utf-8", newline="\n"
            )
    return text_path, exact_text_path, semantic_text_path
