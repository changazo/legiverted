# Changelog

All notable changes to Legiverted will be documented in this file.

The project follows [Semantic Versioning](https://semver.org/) after the first stable release. While the project is pre-1.0, output-schema changes may still be breaking and will be called out explicitly.

## [0.2.0] - 2026-07-20

- Treat local raster OCR below mean confidence 60 as unresolved risk by default; custom profiles may override the threshold.
- Parse Tesseract TSV literally so quoted OCR tokens cannot absorb coordinate rows.
- Detect wide, shallow prompt/code screenshots; the default minimum raster-region page-area ratio is now 0.05.

### Added

- Explicit evidence, reconciled-semantic, and retrieval layers.
- Region-aware single/two-column reading order with Docling-to-native reconciliation, geometric fallback, per-block source/confidence, and evidence mappings.
- Complete-range Docling requests plus persisted page-provenance coverage audits and required/optional failure behavior.
- Mixed-page raster-text risk detection and local region OCR records that supplement rather than replace native text.
- Deterministic block-role classification and repeated header/footer/page-number/stamp exclusion from semantic chunks.
- Dual native-exact and semantic page-bounded corpora, semantic per-page files, provenance-rich page-safe chunks, and paragraph-continuation metadata fields.
- Separate raw visual-asset and canonical scholarly-figure concepts, including duplicate/panel/caption reconciliation warnings.
- Canonical structured-table bundles in JSON, Markdown, HTML, visual-crop metadata, and lossless CSV where rectangular.
- Composite printed-page-token recovery from edge blocks.
- Truthful quality states: `structurally_valid`, `extraction_complete`, `semantic_order_reliable`, and `citation_ready`.
- Content-quality QA codes for reading order, Docling coverage, raster text, figure duplication/caption association, missing table structure, furniture contamination, and absolute path disclosure.
- Synthetic regression coverage for semantic order, mixed raster/native pages, long and incomplete Docling input, figure reconciliation, tables, furniture, printed page tokens, privacy, QA truthfulness, schemas, page safety, and provenance.

### Changed

- The output schema is now `2.0`. This is an intentional breaking change from schema 1.0.
- Machine-readable `ProcessResult` payloads now carry `schema_version: "2.0"`; the v2 schemas enforce that `ok` and available `citation_ready` values agree.
- `make schemas` canonicalizes and validates exactly the 11 schema-2 contracts while preserving the five checked-in schema-1 contracts byte-for-byte; `make schemas-check` is read-only.
- `agent_corpus_page_bounded.*` and `chunks_page_safe.jsonl` now use reconciled semantic order; native physical-order text remains separately available as `native_exact_page_bounded.*` and `pages_raw/`.
- Schema-2 `ok` mirrors `citation_ready`; command completion remains represented by the stable exit code, so optional degradations can generate usable artifacts with exit code 0 and `ok: false`.
- Docling is considered complete only when item provenance represents every requested physical page. Optional incomplete coverage degrades to geometric fallback; required incomplete coverage fails.
- Figure reporting distinguishes raw `visual_asset_count` from `canonical_figure_count`; tables preserve cell structure rather than only crops.
- Compound rasters whose captions identify multiple panels now report the inferred panel count; table-caption provenance is converted from Docling's declared coordinate origin before persistence.
- Page-one abstract/byline roles use deterministic neighbouring structure, and bottom footnotes are deferred until body-column continuations finish.
- Enabled-but-unavailable optional Docling now persists zero coverage and emits `DOCLING_PAGE_COVERAGE_MISMATCH`; required Docling cannot be disabled or unavailable.
- Persistent paths are sanitized by default. Set `record_absolute_paths: true` only to opt into absolute machine-local path recording.

### Security and privacy

- Persistent manifests, reports, and sanitized invocation data omit absolute source/home paths by default.
- No LLM feature, external generative API, hosted inference service, cloud OCR, or API-key dependency was added.

### Migration

- Schema-1.0 consumers must choose the exact or semantic corpus explicitly, follow semantic-to-evidence mappings, use canonical visual counts, and evaluate the four quality states. See [Output Schema](docs/OUTPUT_SCHEMA.md#migration-from-schema-10).

## [0.1.0] - 2026-07-19

### Added

- Deterministic CLI for processing PDFs from arbitrary filesystem locations.
- Page-bounded text corpus with explicit physical-page delimiters.
- Stable page, block, and page-safe chunk identifiers.
- Raw and normalized per-page text, bounding boxes, page labels, printed-page-label detection, page renders, embedded images, and QA overlays.
- SHA-256 source preservation and detailed processing manifests.
- `fast`, `standard`, `academic`, and `strict-citation` profiles.
- Optional local OCRmyPDF, Docling, and GROBID integrations.
- Machine-readable JSON stdout contract and stable exit codes for coding agents.
- Linux/macOS shell, Windows PowerShell, and Python wrapper scripts.
- CI, tests, type checking, linting, Docker support, contribution guidance, and agent instructions.

[0.1.0]: https://github.com/changazo/legiverted/releases/tag/v0.1.0
[0.2.0]: https://github.com/changazo/legiverted/releases/tag/v0.2.0
