# Agent Instructions for Legiverted

This repository is designed for humans and autonomous coding agents. Legiverted is a local, deterministic PDF-processing pipeline. Never add, enable, or invent an LLM, generative API, hosted inference service, API key, or cloud document-processing step.

## Preferred command

Use absolute paths and machine-readable output:

```bash
uv --project /absolute/path/to/legiverted run legiverted process \
  /absolute/path/to/input.pdf \
  --output-root /absolute/path/to/output-root \
  --profile strict-citation \
  --json
```

The PDF may be anywhere the process can read. Do not copy it into the repository unless the user explicitly asks. Relative input and output paths are supported, but wrappers and unattended agents should resolve them before invocation.

## Before processing

1. Run `uv --project /path/to/legiverted run legiverted doctor --json` when dependency availability is unknown.
2. Use `fast` for quick born-digital extraction.
3. Use `academic` for papers where complete-page Docling structure and local GROBID enrichments are useful.
4. Use `strict-citation` when page-level quotation, raster-region checks, and verification matter.
5. Add `--no-grobid` if the local GROBID service is unavailable and starting it is outside the task.
6. Do not disable Docling or OCR merely to make a quality warning disappear; report the degraded state.

## Output contract

Parse `--json` stdout as exactly one JSON object. Do not scrape human-readable stderr. On completion, consume at least:

- `schema_version`;
- `output_dir`;
- `manifest`;
- `primary_corpus`;
- `page_count` and `warning_count`;
- `structurally_valid`;
- `extraction_complete`;
- `semantic_order_reliable`;
- `citation_ready`.

In schema 2.0, `ok` mirrors `citation_ready`. Exit code 0 means processing completed under the configured policy; it may coexist with `ok: false` when optional degradations produced usable but non-certified output. Inspect every quality field and issue.

## Three-layer discipline

- Evidence: never modify `source/original.pdf`, `pages_raw/`, native text, physical block order, page images, hashes, or bounding boxes.
- Reconciled semantics: Docling mappings, geometric order, block roles, raster OCR regions, canonical figures/tables, confidence, and unresolved mappings are derived.
- Retrieval: semantic corpora and chunks must retain exact evidence block IDs, physical pages, and bounding boxes.

Never replace raw/native text with normalized, OCR-derived, or reconstructed text. Region OCR is a separate evidence-derived record linked to its page and crop.

## Corpus selection

- Search `corpus/semantic_page_bounded.*` or `chunks/chunks_page_safe.jsonl` for comprehension and retrieval.
- Use `corpus/native_exact_page_bounded.*`, `pages_raw/`, or `structured/blocks.jsonl` for text-side quotation verification.
- Treat `agent_corpus_page_bounded.*` as the semantic primary alias, not the exact/native corpus.
- Inspect `page_images/` or `source/original.pdf` before asserting exact punctuation, equations, or unusual glyphs.

Citation-safe chunks never cross physical PDF pages. Follow `semantic_block_ids`, native `block_ids`, `block_bboxes`, OCR-region IDs, and source character ranges back to evidence.

## Docling and OCR

When Docling is enabled, inspect `extractors/docling/coverage.json` rather than inferring success from file presence. Optional incomplete coverage emits `DOCLING_PAGE_COVERAGE_MISMATCH` and uses deterministic geometric fallback; required incomplete coverage must fail.

Inspect `structured/ocr_regions.jsonl` and `RASTER_TEXT_RISK` issues for mixed pages containing native captions plus rasterized body text. Successful local OCR supplements semantics and never overwrites the native layer.

## Figures, tables, and page labels

- `visual_asset_count` counts raw extractor assets; `canonical_figure_count` counts reconciled scholarly figures.
- Use canonical table JSON/Markdown/HTML and optional CSV rather than treating a crop as table structure.
- A printed page label is distinct from the one-based physical page and the internal PDF page label. Preserve which system was cited.

## Quality and failures

Read `qa/qa_report.json`, `processing_report.json`, and `manifest.json`. Honor nonzero exit codes as command failures. When exit code is 0 but `ok` is false, report that artifacts were generated in degraded/non-citation-ready state rather than calling the document complete. For every unresolved warning, report the affected physical pages and issue codes.

Do not use `--overwrite` unless the user explicitly requests replacement or the current task is regenerating disposable test output. Document directories include a source-hash prefix, so repeated inputs normally resolve to the same location.

## Privacy

Persistent artifacts omit absolute source/home paths by default. Leave `record_absolute_paths: false` unless the user explicitly requests machine-local path recording. The immediate CLI response may contain absolute runtime paths for orchestration.

## Local regression material

Do not commit copyrighted input PDFs or their full generated outputs. They may remain outside version control as a manual regression suite. Commit only synthetic, generated, or redistributable fixtures.
