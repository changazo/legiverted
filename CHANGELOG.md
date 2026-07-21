# Changelog

All notable changes to Legiverted will be documented in this file.

The project follows [Semantic Versioning](https://semver.org/) after the first stable release. While the project is pre-1.0, output-schema changes may still be breaking and will be called out explicitly.

## [0.4.0] - 2026-07-21

### Added

- Optional local, non-generative Docling picture classification with explicit `docling.classify_pictures` and `docling.picture_images_scale` configuration. It is enabled by the `academic` and `strict-citation` profiles and disabled by `fast` and `standard`.
- A policy-restricted Docling pipeline constructs only permitted page-analysis and picture-classification stages; disabled VLM/generative wrappers are never instantiated. Classifier compilation is disabled for portable execution, while on-demand crop scale remains explicit and cache-keyed.
- `structured/picture_classifications.jsonl` with stable page-local IDs, Docling source element/page/bounding-box provenance, ordered label/score/classifier predictions, raw-asset and canonical-figure links, confidence, warnings, and explicit unresolved state.
- Additive schema-3.0 picture-classification contract and optional classification metadata on raw visual and canonical-figure records. Classification remains a semantic signal and cannot independently promote an asset to a scholarly figure.
- Classification counts and paths in manifests/reports, artifact-registry entries with hashes and record counts, page-level read-only diagnostics, and Docling coverage-stage auditing.
- Scoped QA codes `PICTURE_CLASSIFICATION_UNAVAILABLE`, `PICTURE_CLASSIFICATION_FAILED`, `PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED`, `PICTURE_CLASSIFICATION_LOW_CONFIDENCE`, `PICTURE_CLASSIFICATION_CONFLICT`, and `ENRICHMENT_ARTIFACT_MISSING_FROM_REGISTRY`.

### Changed

- Package version is `0.4.0`; output schema remains `3.0`. Existing schema-3.0 consumers can ignore the additive artifact and optional fields without migration.
- Docling provenance now records the resolved classifier repository, immutable snapshot revision, classification settings and stage status. Its cache key includes classification enablement, picture scale, Docling version, and complete resolved conversion/classifier configuration.
- Pinned Docling 2.113 classifies from page-backend crops, so `generate_picture_images` remains disabled to preserve bounded memory. Page batching, bounded queues, conservative threads, and complete-only cache writes remain in force.
- Disabled classification preserves Docling's `1.0` structural image scale for `fast`/`standard`; enabled profiles apply the configured picture scale to preprocessing and on-demand crops while recording requested and resolved values separately.
- Furniture-like picture labels may support existing caption/geometry/containment/duplication gates, but raw assets remain preserved and classification alone never determines canonical-figure membership.

### Security and privacy

- No LLM, VLM, generative feature, external API, hosted inference service, cloud OCR, API key, or cloud document-processing path was added. Docling remote services and external plugins remain disabled. Formula/code, picture-description, and generative chart stages are omitted from the restricted pipeline; formula/code flags stay false and no canonical formula/code layers are emitted.
- Classifier weights may require a one-time installation download, but document content is processed locally. Persistent paths retain the existing privacy-safe defaults.

## [0.3.1] - 2026-07-20

### Fixed

- Reading-order QA now distinguishes concrete sequence ambiguity from non-blocking enrichment mapping gaps. Unmatched Docling records remain persisted and measurable, but do not invalidate a high-confidence, monotonic geometric order by themselves.
- Column diagnostics operate on scholarly body regions rather than treating deferred footnotes, affiliations, captions, or other auxiliary bands as column re-entry.
- Regional OCR uses deterministic local retry/consensus evidence and conservative vertical-panel segmentation before declaring a text-bearing raster unresolved.
- Global Docling/native reconciliation handles split and merged text more completely while retaining every unresolved enrichment record for audit; typed notes use text, geometry, and role evidence without inventing anchors.
- Multi-panel figures can inherit one shared caption only when alignment, proximity, and caption evidence support the grouping; contained legends/colorbars can join a larger host figure, while confidently recognized branding and promotional vectors remain raw assets instead of scholarly figures.
- PyMuPDF embedded-image captions now require size-aware distance, orientation, and horizontal-overlap evidence, preventing distant title icons from inheriting unrelated figure captions.
- Unlinked Docling tables can recover a page-local caption from conservative geometry while narrative references and Figure captions are rejected; a structured table with no reliable caption now emits `TABLE_CAPTION_ASSOCIATION_RISK`.

### Changed

- Package version is `0.3.1`; output schema remains `3.0` and requires no schema migration from 0.3.0.
- Citation readiness remains conservative: only resolved OCR, demonstrably safe semantic order, valid provenance, and resolved scholarly visual/table associations can pass the strict profile.

### Security and privacy

- No LLM, generative API, hosted inference service, cloud OCR, API key, or optional cloud-processing path was added.

## [0.3.0] - 2026-07-20

### Added

- Output schema `3.0`, with 19 Draft 2020-12 contracts under `schemas/v3/`; schema 1.0 and 2.0 remain byte-for-byte preserved.
- Explicit Docling-to-native mapping records for deterministic `one_to_one`, `one_to_many`, and `many_to_one` relations, including text, bounding-box, role, sequence, total scores, and unresolved reasons.
- Page-local order diagnostics that identify the region, transition, related mappings, confidence, and reason behind semantic-order decisions or warnings.
- Scoped document, page, and chunk quality assessments with stable issue IDs, dimensions, reasons, and the four readiness states.
- Optional deterministic cross-page paragraph assemblies that retain page-safe source segments and never replace citation-safe chunks.
- Typed, evidence-linked note records for affiliations, author notes, correspondence, equal-contribution notes, scholarly footnotes, endnotes, and unresolved notes.
- OCR preprocessing, Tesseract word-level boxes, content-addressed local OCR cache records, and cache provenance.
- Content-addressed Docling conversion caching, configurable page batching, and explicit reliable/unreliable page lists.
- Vector-visual region detection and semantic exclusion/linking for text inside charts, diagrams, advertisements, and other drawing-heavy areas.
- `artifact_registry.json`, containing relative artifact paths, media types, schema references, record counts, and SHA-256 hashes.
- Read-only `legiverted inspect-page` and `legiverted qa` commands for existing schema-2.0 and schema-3.0 output directories.
- Synthetic automated fixtures plus a manual regression suite of seven local, non-redistributable PDFs. Neither the PDFs nor their full outputs are tracked.

### Changed

- Package version is `0.3.0`; new processing runs emit `schema_version: "3.0"`.
- Agent-facing pages and chunks now expose scoped quality and paragraph IDs while retaining physical-page safety and evidence provenance.
- Semantic blocks link to mapping, figure, table, OCR, and continuation records without modifying native evidence.
- QA issues now include stable `issue_id`, quality dimension, scope, optional chunk ID, and structured evidence.
- Docling page reliability is distinct from page presence. Pages represented by an unreliable conversion batch use deterministic fallback rather than being treated as reliable Docling order.
- The deprecated Docling `generate_table_images` option was removed.
- OCR cache keys include source-image bytes, engine/version, languages, PSM, and preprocessing configuration; stale or incompatible entries are not reused.
- Vector-only regions are recorded separately from embedded raster assets and canonical scholarly figures.
- `make schemas` generates schema 3.0 only, and `make schemas-check` verifies freshness while proving retained schema 1.0/2.0 contracts were not modified.

### Migration

- Schema-2.0 consumers must select contracts under `schemas/v3/`, accept the new scoped-quality fields, and follow explicit mapping/diagnostic/paragraph/note artifacts.
- Semantic block and chunk IDs can change when improved reconciliation changes reading order. Physical pages, native evidence block IDs, source hashes, and bounding boxes remain the stable migration anchors.
- `structured/footnotes.jsonl` remains a compatibility-oriented subset; new consumers should use `structured/notes.jsonl`.
- Cross-page assemblies are comprehension aids only. Citation-safe retrieval remains page bounded.

### Security and privacy

- No LLM, generative API, hosted inference service, cloud OCR, API key, or optional cloud-processing path was added.
- Cache locations and runtime absolute paths are not persisted as provenance paths; artifacts retain content keys and relative output paths.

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
[0.3.0]: https://github.com/changazo/legiverted/releases/tag/v0.3.0
[0.3.1]: https://github.com/changazo/legiverted/releases/tag/v0.3.1
[0.4.0]: https://github.com/changazo/legiverted/releases/tag/v0.4.0
