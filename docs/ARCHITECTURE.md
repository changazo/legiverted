# Architecture

## Design principles

1. Preserve the source and its physical page boundaries.
2. Keep native evidence immutable and separately addressable.
3. Reconcile semantics deterministically without replacing evidence.
4. Expose uncertainty, degraded extraction, and optional-component failure.
5. Keep every retrieval record traceable to evidence block IDs and bounding boxes.
6. Run locally, non-interactively, and without an LLM, hosted inference service, or API key.
7. Make the CLI safe for unattended human and agent execution.

## Three-layer pipeline

```text
input PDF
  |
  v
evidence layer
  validation + SHA-256 + immutable source copy
  pypdf metadata and internal page labels
  native PyMuPDF text, spans, fonts, bounding boxes and physical order
  embedded visual assets, printed-page tokens and page renders
  |
  v
reconciled semantic layer
  complete-page Docling conversion and provenance audit, when enabled
  Docling-to-PyMuPDF matching by page, geometry, text and role
  region-aware geometric reading-order fallback
  deterministic block-role and repeated-furniture classification
  mixed-page raster-risk detection and local region OCR
  canonical figure and table reconciliation
  confidence, unresolved mappings and degradation records
  |
  v
retrieval layer
  native exact and semantic page-bounded corpora
  per-page semantic files and table anchors
  semantic page-safe chunks with evidence provenance
  references and notes from optional local GROBID
  truthful QA states, issues and visual overlays
  manifest and processing report
```

Docling, Tesseract/OCRmyPDF, and GROBID are local processing components. Legiverted has no LLM path, optional LLM switch, generative API, or cloud inference dependency. A first Docling installation may download model artifacts; processing can be run offline once dependencies and artifacts are present.

## Evidence layer

The evidence layer is extraction-oriented and must not be rewritten by normalization, OCR, or semantic reconstruction. It contains:

- `source/original.pdf` and `source/sha256.txt`;
- source metadata and internal PDF page labels;
- `pages_raw/page_XXXX.txt` from native physical extraction;
- `structured/pages.jsonl` and `structured/blocks.jsonl`, including geometry and `physical_order_index`;
- page renders under `page_images/`;
- embedded visual assets and their extractor provenance.

`source/ocr_enriched.pdf`, when produced, is a derivative. Region OCR is also derived evidence and never replaces `raw_text`, native blocks, or `source/original.pdf`.

## Reconciled semantic layer

The semantic layer derives a useful scholarly reading order while retaining exact links to evidence. Each semantic block records at least:

```json
{
  "physical_order_index": 12,
  "semantic_order_index": 7,
  "semantic_order_source": "docling",
  "semantic_order_confidence": 0.95,
  "evidence_block_ids": ["P0004-B0013"],
  "evidence_bboxes": [{"x0": 72.0, "y0": 220.0, "x1": 288.0, "y1": 310.0}]
}
```

The source hierarchy is:

1. `docling` only when the physical page has complete, reliable Docling provenance and enough native blocks can be reconciled;
2. `geometric_fallback` for a deterministic, region-aware column layout;
3. `native_single_column` when the page is reliably single-column;
4. `ocr_region` for text derived from a detected raster region.

The geometric fallback segments a page vertically around full-width material before ordering columns inside each region. Titles, author blocks, full-width headings, spanning figures/tables, captions, footnotes, headers, footers, and side stamps therefore do not force a naive page-wide left-then-right sort.

Block roles include `title`, `author`, `byline`, `affiliation`, `abstract`, `heading`, `body`, `list`, `caption`, `table_text`, `figure_text`, `footnote`, `header`, `footer`, `page_number`, `sidebar`, `stamp`, and `unknown`. Repeated furniture remains in evidence but is excluded from semantic chunks by default.

## Docling coverage contract

Before conversion, Legiverted determines the physical page count and explicitly requests the full one-based range. `extractors/docling/coverage.json` records the requested range, pages represented by item provenance, missing and unexpected pages, coverage ratio, conversion status, Docling version, and resolved local configuration.

A successful converter return is not sufficient. Incomplete coverage emits `DOCLING_PAGE_COVERAGE_MISMATCH`. Optional Docling degrades to deterministic geometric ordering; required Docling causes a nonzero processing failure.

## Mixed native/raster pages

Document-wide low-character heuristics cannot detect a screenshot that shares a page with a native caption. Legiverted also evaluates individual image/page-render regions using image area, native-text overlap and density, and screenshot-like geometry. The default 0.05 page-area threshold and aspect-ratio support through 10:1 retain wide prompt/code strips as well as larger document screenshots. Risk regions are preserved under `ocr_regions/` and recorded with page, bounding box, source asset, risk score, OCR engine/version/languages/parameters, text, and confidence when available.

Successful local region OCR contributes a separately identified semantic block. Unavailable, failed, or low-confidence OCR emits `RASTER_TEXT_RISK` and lowers extraction/citation readiness.

## Canonical figures and tables

Raw visual assets are not scholarly-figure counts. Legiverted retains every extractor asset while reconciling duplicates and panels using page, geometry, image hashes, figure number, caption relationships, and extractor provenance. Manifests therefore distinguish `visual_asset_count` from `canonical_figure_count`.

Canonical tables preserve their caption, page, geometry, extractor provenance, cell grid, visual crop, confidence, and warnings. Bundles include JSON, Markdown, HTML with row/column spans, and CSV only when a lossless rectangular export is possible. Semantic corpora contain anchors to these representations.

## Retrieval and citation safety

The retrieval layer provides two intentionally different corpora:

- `native_exact_page_bounded`: physical/native order with minimally transformed native evidence for quotation verification;
- `semantic_page_bounded`: deterministic reading order and normalized semantic text for search, comprehension, and embeddings.

`agent_corpus_page_bounded.*` is the semantic agent-facing alias. `chunks/chunks_page_safe.jsonl` is built from semantic order, never crosses a physical page, and lists semantic IDs, evidence block IDs, evidence bounding boxes, omitted furniture IDs, OCR-region IDs, source modes, and confidence.

Semantic chunks are discovery aids. Exact quotations still require verification against native evidence, a page render, or the original PDF.

## Quality model

Structural file integrity and content quality are independent. QA derives four explicit booleans:

- `structurally_valid`: page, marker, ID, and page-safety invariants hold and no structural error is present;
- `extraction_complete`: structurally valid and no known content gap such as missing Docling pages, unresolved raster text, or missing table structure remains;
- `semantic_order_reliable`: structurally valid and no unresolved reading-order, furniture, or caption-association risk remains;
- `citation_ready`: all three preceding conditions are true.

An output can therefore be structurally valid while incomplete or unsuitable for citation. Every QA issue includes severity, code, optional physical page, related IDs, evidence, and suggested remediation.

## Path privacy

Persistent artifacts use the source basename, SHA-256, stable document ID, relative output paths, and sanitized invocation arguments by default. Absolute runtime paths may still appear in the immediate CLI response because the caller needs them. Set `record_absolute_paths: true` only when intentionally archiving machine-local paths; otherwise QA reports `ABSOLUTE_PATH_DISCLOSURE` if a persisted artifact leaks one.
