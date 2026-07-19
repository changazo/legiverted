# Agent Instructions for Legiverted

This repository is designed to be operated by humans and coding agents. Follow these rules when an agent is asked to process a PDF.

## Preferred command

Use absolute paths and machine-readable output:

```bash
uv --project /absolute/path/to/legiverted run legiverted process \
  /absolute/path/to/input.pdf \
  --output-root /absolute/path/to/output-root \
  --profile strict-citation \
  --json
```

The PDF may be located anywhere the current process can read. Do not copy it into the repository unless the user explicitly asks.

## Before processing

1. Run `uv --project /path/to/legiverted run legiverted doctor --json` when dependency availability is unknown.
2. Use `fast` for a quick born-digital extraction.
3. Use `academic` for papers when Docling and local GROBID enrichments are useful.
4. Use `strict-citation` when page-level quotation and verification matter.
5. Add `--no-grobid` if no local GROBID service is running and startup is outside the request scope.
6. Never enable or invent an LLM/API processing step. Legiverted deliberately has none.

## Output contract

On success, parse stdout as one JSON object and use:

- `output_dir`
- `manifest`
- `primary_corpus`
- `page_count`
- `warning_count`

Do not scrape human-readable stderr.

## Source integrity

- Never modify `source/original.pdf`.
- Verify the SHA-256 in `manifest.json` when provenance matters.
- Treat `source/original.pdf` and `page_images/` as the final verification layer.
- Do not quote from a semantic enrichment without checking the matching physical page.

## Citation workflow

1. Search `chunks/chunks_page_safe.jsonl`.
2. Resolve the matching page and block IDs.
3. Read the block in `structured/blocks.jsonl` or the page-bounded corpus.
4. Verify exact punctuation in `pages_raw/`, `page_images/`, or the original PDF.
5. Report whether the cited page is a physical PDF page, internal PDF label, or printed page label.

## Overwrite policy

Do not use `--overwrite` unless the user explicitly requests replacement or the current task is regenerating a disposable test output. A document folder includes a source hash prefix, so repeated inputs should normally resolve to the same directory.

## Failures

Honor exit codes. Do not claim success when `ok` is false or the process exits nonzero. If a non-required enrichment is unavailable, the core corpus may still be valid; inspect `manifest.json`, `processing_report.json`, and `qa/qa_report.json`.
