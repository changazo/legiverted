# Output Schema

Legiverted outputs are directory-based, self-describing, and validated against Draft 2020-12 JSON Schemas. Version 0.2.0 uses output schema `2.0`.

The five root-level `schemas/*.schema.json` files remain the legacy schema-1.0 contracts. Schema-2.0 contracts live under `schemas/v2/` and cover the manifest, process result, page, text block, chunk, semantic block, OCR region, Docling coverage, canonical figure, canonical table, and QA report.

Run `make schemas` after intentional model or contract changes; it canonicalizes and validates all 11 files under `schemas/v2/` without touching the five retained 1.0 schemas. `make schemas-check` fails on non-canonical or invalid 2.0 contracts without rewriting them. A consumer should read `schema_version` before selecting a schema and parsing records.

## Directory layout

```text
<document_id>/
|-- README.md
|-- manifest.json
|-- processing_report.json
|-- source/
|   |-- original.pdf
|   |-- sha256.txt
|   |-- pdf_metadata.json
|   `-- ocr_enriched.pdf                 # only when document OCR runs
|-- corpus/
|   |-- agent_corpus_page_bounded.txt    # semantic alias and primary corpus
|   |-- agent_corpus_page_bounded.md
|   |-- semantic_page_bounded.txt
|   |-- semantic_page_bounded.md
|   |-- native_exact_page_bounded.txt
|   |-- native_exact_page_bounded.md
|   `-- document_normalized.txt
|-- pages/                               # semantic page Markdown
|-- pages_semantic/                      # explicit semantic page Markdown
|-- pages_raw/                           # untouched native page text
|-- page_images/
|-- ocr_regions/                         # derived region crops
|-- figures/
|   `-- canonical/
|-- tables/
|   `-- canonical/                       # JSON/Markdown/HTML/optional CSV bundles
|-- structured/
|   |-- pages.jsonl
|   |-- blocks.jsonl
|   |-- semantic_blocks.jsonl
|   |-- ocr_regions.jsonl
|   |-- embedded_images.jsonl
|   |-- figures.jsonl
|   |-- canonical_figures.jsonl
|   |-- tables.jsonl
|   |-- canonical_tables.jsonl
|   |-- references.jsonl
|   `-- footnotes.jsonl
|-- chunks/chunks_page_safe.jsonl
|-- extractors/
|   |-- docling/
|   |   |-- document.json
|   |   |-- document.md
|   |   `-- coverage.json
|   `-- grobid/
`-- qa/
    |-- qa_report.json
    |-- suspicious_pages.jsonl
    `-- visual_overlays/
```

Some optional extractor files are empty or absent when the corresponding component is disabled or unavailable. Their tool status and any degradation are explicit in the reports; file presence alone never means extraction succeeded.

## Manifest and process result

`manifest.json` is the persisted run contract. Important schema 2.0 additions are:

- `exact_corpus` and `semantic_corpus`, alongside the semantic `primary_corpus`;
- `visual_asset_count`, `canonical_figure_count`, and `canonical_table_count`;
- `docling_coverage`;
- `quality.structurally_valid`;
- `quality.extraction_complete`;
- `quality.semantic_order_reliable`;
- `quality.citation_ready`.

The immediate `--json` `ProcessResult` explicitly carries `schema_version: "2.0"`. It may contain absolute `output_dir`, `manifest`, and `primary_corpus` paths for orchestration and exposes the four quality booleans. Persistent artifacts omit absolute source/home paths unless `record_absolute_paths: true`.

In schema 2.0, `ok` mirrors `citation_ready`; the JSON Schema rejects contradictory boolean pairs. Failures raised before QA may use `ok: false` with `citation_ready: null`. Command completion is represented by the process exit code: optional degradations can yield exit code 0, persisted artifacts, and `ok: false`. Consumers must inspect all quality booleans and QA issues.

## Evidence records

### `structured/pages.jsonl`

One record per physical PDF page. Important fields include:

- `page_index` and `page_number`;
- internal `pdf_page_label` and detected `printed_page_label`;
- `width`, `height`, and `rotation`;
- `extraction_source`;
- immutable `raw_text` and derived `normalized_text`;
- derived `semantic_text`, semantic source/confidence, and semantic block IDs;
- excluded furniture block IDs;
- native blocks, embedded-image IDs, and page-render path.

Printed page labels retain the exact source edge block and token geometry where recoverable; composite strings such as `25 APRIL 2019 | VOL 568 | NATURE | 477` may resolve to token `477` without discarding the source block.

### `structured/blocks.jsonl`

Native evidence blocks use stable `P####-B####` IDs and retain page, geometry, lines, spans, fonts, sizes, flags, colors, text, and `physical_order_index`. Schema 2.0 also attaches derived semantic order, role, confidence, Docling mappings, and exclusion flags without altering the native text.

## Reconciled semantic records

### `structured/semantic_blocks.jsonl`

Each semantic record includes:

- stable semantic block ID and physical page;
- `physical_order_index` and `semantic_order_index`;
- `semantic_order_source`: `docling`, `geometric_fallback`, `native_single_column`, or `ocr_region`;
- semantic-order and role confidence;
- classified block role;
- semantic text;
- evidence block IDs and bounding boxes;
- Docling element IDs and OCR-region IDs;
- chunk exclusion flag;
- optional paragraph continuation metadata.

An OCR-derived record has an OCR-region provenance link; it does not masquerade as native evidence.

### `structured/ocr_regions.jsonl`

Each region records its page and bounding box, source render/assets, area and native-overlap diagnostics, risk score, screenshot classification, OCR attempt/success, local engine/version/languages/parameters, confidence, text, and crop path. Low-confidence or unsuccessful records remain present for audit.

### Docling coverage

`extractors/docling/coverage.json` and `manifest.docling_coverage` record:

- requested one-based page range and page list;
- pages seen in item provenance;
- missing pages and coverage ratio;
- complete/incomplete state;
- Docling version and resolved conversion configuration.

Incomplete optional coverage emits `DOCLING_PAGE_COVERAGE_MISMATCH` and uses geometric fallback. Incomplete required coverage fails processing with a nonzero exit code.

## Page-bounded corpora and chunks

`corpus/native_exact_page_bounded.*` preserves physical/native ordering and is the text-side verification corpus. `corpus/semantic_page_bounded.*` uses reconciled semantic order and excludes repeated furniture by default. `agent_corpus_page_bounded.*` is the semantic primary alias retained for convenient consumers.

All variants use explicit `PDF_PAGE_START` and `PDF_PAGE_END` markers. Page-safe chunks are produced from semantic blocks and each chunk belongs to exactly one physical page. Besides text and labels, a chunk includes:

- native evidence `block_ids` and `block_bboxes`;
- `semantic_block_ids`;
- omitted evidence/furniture IDs;
- OCR-region IDs;
- semantic-order sources and aggregate confidence;
- source character ranges.

The validator rejects chunks with foreign-page evidence IDs.

## Figures and tables

`structured/embedded_images.jsonl` and `structured/figures.jsonl` retain raw extractor assets. `structured/canonical_figures.jsonl` groups assets that represent one scholarly figure and records the figure number, resolved caption, pages/bounding boxes, asset IDs, extractor sources, confidence, and warnings. `visual_asset_count` therefore must not be interpreted as a scholarly-figure count.

`structured/tables.jsonl` retains raw table detections. `structured/canonical_tables.jsonl` points to canonical bundles containing:

- logical cell-grid JSON;
- Markdown;
- HTML preserving row and column spans;
- CSV when the grid is rectangular and lossless;
- visual crop metadata;
- caption, physical page/bounding box, extractor provenance, confidence, and warnings.

The semantic corpus includes table anchors that point to canonical representations.

## QA report

`qa/qa_report.json` separates `error_count`, `warning_count`, issues, and the four quality booleans. Issues contain `severity`, `code`, `message`, optional `page_number`, `related_ids`, structured `evidence`, and `suggested_remediation`.

Content-quality codes introduced in schema 2.0 include:

```text
READING_ORDER_COLUMN_INTERLEAVING_RISK
DOCLING_PAGE_COVERAGE_MISMATCH
RASTER_TEXT_RISK
FIGURE_DUPLICATE_RISK
FIGURE_CAPTION_ASSOCIATION_RISK
TABLE_STRUCTURE_MISSING
SEMANTIC_CHUNK_FURNITURE_CONTAMINATION
ABSOLUTE_PATH_DISCLOSURE
```

## Migration from schema 1.0

Schema 2.0 is intentionally breaking because schema 1.0 sent native PyMuPDF order directly into the agent corpus and exposed only undifferentiated success/error counts.

Consumers migrating from 1.0 should:

1. require both `ProcessResult.schema_version == "2.0"` and `manifest.schema_version == "2.0"` before using new fields;
2. treat `primary_corpus` as semantic and use `exact_corpus` or `native_exact_page_bounded.*` for quotation verification;
3. stop assuming chunk order is native block order;
4. follow `semantic_block_ids`, `block_ids`, and `block_bboxes` for provenance;
5. replace `figure_count` assumptions with `visual_asset_count` or `canonical_figure_count`, as appropriate;
6. inspect all four quality booleans instead of treating `ok` or zero structural errors as content certification;
7. tolerate optional/degraded Docling by reading its coverage record;
8. stop expecting absolute source or output paths in persistent manifests unless explicitly enabled.

Do not mix records from schema 1.0 and 2.0 in one index without an explicit adapter.
