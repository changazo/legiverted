from __future__ import annotations

from pathlib import Path

import orjson
import pymupdf

from legiverted.pipeline import process_pdf


def create_pdf(path: Path) -> None:
    document = pymupdf.open()
    for number in (1, 2):
        page = document.new_page(width=612, height=792)
        page.insert_text((72, 72), f"Synthetic Paper — Page {number}", fontsize=16)
        page.insert_textbox(
            pymupdf.Rect(72, 120, 540, 700),
            (f"This is stable research text on physical page {number}. " * 20),
            fontsize=11,
        )
        page.insert_text((520, 770), str(100 + number), fontsize=9)
    document.save(path)
    document.close()


def test_fast_pipeline_generates_agent_pack(tmp_path: Path) -> None:
    pdf = tmp_path / "synthetic.pdf"
    create_pdf(pdf)
    result = process_pdf(
        pdf,
        output_root=tmp_path / "out",
        profile="fast",
        overwrite=False,
        command=["test"],
    )
    assert result.ok
    output = Path(result.output_dir or "")
    assert (output / "source" / "original.pdf").exists()
    assert (output / "corpus" / "agent_corpus_page_bounded.txt").exists()
    corpus = (output / "corpus" / "agent_corpus_page_bounded.txt").read_text(encoding="utf-8")
    assert corpus.count("<<<PDF_PAGE_START") == 2
    assert corpus.count("<<<PDF_PAGE_END") == 2

    chunks = [
        orjson.loads(line)
        for line in (output / "chunks" / "chunks_page_safe.jsonl").read_bytes().splitlines()
        if line
    ]
    assert chunks
    assert all(
        all(block.startswith(f"P{chunk['page_number']:04d}-") for block in chunk["block_ids"])
        for chunk in chunks
    )

    manifest = orjson.loads((output / "manifest.json").read_bytes())
    assert manifest["input_sha256"]
    assert manifest["page_count"] == 2
    assert manifest["qa_error_count"] == 0
