# Agent Instructions for Legiverted

This repository is designed for humans and autonomous coding agents. Legiverted is a local, deterministic PDF-processing pipeline. Never add, enable, or invent an LLM, VLM, generative API, hosted inference service, API key, cloud OCR, or cloud document-processing step. Docling picture classification is the supported local, non-generative semantic enrichment; formula and code enrichment remain forced off because the supported Docling implementation is VLM-backed.

## Preferred command

Use explicit paths and machine-readable output:

```bash
uv --project /absolute/path/to/legiverted run legiverted process \
  /absolute/path/to/input.pdf \
  --output-root /absolute/path/to/output-root \
  --profile strict-citation \
  --json
```

The PDF may be anywhere the process can read. Do not copy it into the repository unless explicitly requested. Relative input/output paths are supported, but wrappers and unattended agents should resolve them before invocation.

## Before processing

1. Run `uv --project /path/to/legiverted run legiverted doctor --json` when dependency availability is unknown.
2. Use `fast` for quick born-digital extraction.
3. Use `academic` when complete-page local Docling structure, picture classification, and local GROBID enrichment are useful.
4. Use `strict-citation` when the same local picture classification plus page-level quotation, raster-region checks, and verification matter.
5. Add `--no-grobid` if the local service is unavailable and starting it is outside task scope.
6. Do not disable Docling or OCR merely to make a quality warning disappear; report degraded state.

## Output contract

Parse `--json` stdout as exactly one JSON object. Do not scrape human-readable stderr. New runs use schema `3.0`. Consume at least:

- `schema_version`;
- `output_dir`, `manifest`, and `primary_corpus`;
- `page_count` and `warning_count`;
- `structurally_valid`;
- `extraction_complete`;
- `semantic_order_reliable`;
- `citation_ready`;
- `ok`, `error`, and `exit_code`.

`ok` mirrors document-level `citation_ready`. Exit code 0 means processing completed under configured policy; it may coexist with `ok: false` when optional degradations produced usable but non-certified output. Inspect document/page/chunk quality and every relevant issue before using content.

## Three-layer discipline

- **Evidence:** never modify `source/original.pdf`, hashes, `pages_raw/`, native block text/order/spans/bounding boxes, page labels, renders, or raw source assets.
- **Reconciled semantics:** Docling mappings, order diagnostics, geometric fallback, roles/furniture, raster OCR, picture classifications, vector visuals, canonical figures/tables, typed notes, and continuations are deterministic derivatives.
- **Retrieval:** semantic corpora and chunks must retain physical pages and exact links to evidence IDs/bounding boxes; paragraph assemblies never replace page-safe chunks.

Never replace raw/native text with normalized, OCR-derived, reconstructed, or assembled text. Region OCR is a separate evidence-derived record linked to its source page, crop, and cache provenance.

## Corpus and citation selection

- Search `corpus/semantic_page_bounded.*` or `chunks/chunks_page_safe.jsonl` for comprehension/retrieval.
- Treat `agent_corpus_page_bounded.*` as the semantic primary alias, not the exact corpus.
- Use `corpus/native_exact_page_bounded.*`, `pages_raw/`, or `structured/blocks.jsonl` for text-side quotation verification.
- Inspect `page_images/` or `source/original.pdf` before asserting exact punctuation, equations, or unusual glyphs.
- State whether a citation uses the physical page, internal PDF label, or printed token.

Citation-safe chunks never cross physical pages. Follow semantic, mapping, native block, bounding-box, OCR, and source-character references back to evidence. Cross-page paragraph assemblies are comprehension aids only and must be cited through their page-safe segments.

## Read-only inspection

Inspect an existing schema-2.0 or schema-3.0 output without reprocessing:

```bash
uv --project /path/to/legiverted run legiverted inspect-page \
  /path/to/document-output 7 --json

uv --project /path/to/legiverted run legiverted qa \
  /path/to/document-output --page 7 --json
```

`inspect-page` joins evidence, semantic blocks, mappings, order diagnostics, continuations, chunks, OCR, figures, picture classifications, vector visuals, tables, notes, scoped quality, and QA issues. `qa` returns document quality or a page-filtered issue view.

## Docling, mappings, and OCR

When Docling is enabled, inspect `extractors/docling/coverage.json`: requested/seen/missing pages, batches, reliable/unreliable pages, configuration, and cache provenance. Optional incomplete/unreliable coverage warns and uses deterministic fallback; required incomplete coverage fails. Never infer success from file presence or converter return alone.

For picture classification, `academic` and `strict-citation` enable `docling.classify_pictures`; `fast` and `standard` disable it. `docling.picture_images_scale` controls the local classifier's on-demand crop scale. Pinned Docling 2.113 reads page-backend crops, so `generate_picture_images` remains false; compiled classifier inference is also disabled for portability. Legiverted's restricted Docling pipeline omits all VLM/generative stages instead of constructing disabled wrappers. Inspect configured/requested/effective state, resolved classifier repository/revision, stage audit, cache key/hit, and source-item versus page-record counts instead of assuming the requested stage succeeded.

Inspect `structured/semantic_mappings.jsonl` and `structured/order_diagnostics.jsonl` for unmatched elements, grouped mappings, and suspicious transitions. Do not silently accept low-confidence Docling order.

Inspect `structured/ocr_regions.jsonl` and `RASTER_TEXT_RISK` for mixed native/raster pages. Read `parameters.outcome`, `selection`, `usable_for_semantics`, and `residual_risk`; a returned OCR string alone is not proof of reliable extraction. Successful local OCR supplements semantics and retains attempts, preprocessing, cache, confidence, and word-box provenance; it never overwrites or duplicates native text. Unavailable/failed/low-confidence OCR remains a risk.

## Figures, vector visuals, tables, notes, and labels

- `visual_asset_count` counts raw extractor assets; `canonical_figure_count` counts reconciled scholarly figures.
- `structured/picture_classifications.jsonl` records local non-generative labels/scores, Docling source/page/box, classifier ID, raw/canonical links, confidence, warnings, and unresolved provenance. A label never establishes scholarly-figure status by itself.
- `structured/vector_visuals.jsonl` records drawing-heavy regions separately from embedded rasters and canonical figures.
- `LIKELY_PAGE_FURNITURE` retains branding/promotional vector geometry as raw evidence while excluding it from scholarly-figure counts. `spatial_multipanel_group` means explicit subfigure references and page geometry support one shared caption; inspect all member assets and boxes before citing it.
- Use canonical table JSON/Markdown/HTML and optional lossless CSV, then verify values against the crop/page.
- Treat `TABLE_CAPTION_ASSOCIATION_RISK` as citation-blocking even when a table has a valid cell grid; it is distinct from `TABLE_STRUCTURE_MISSING`.
- Use `structured/notes.jsonl` for typed notes; `footnotes.jsonl` is a compatibility subset.
- A printed label is distinct from one-based physical page and internal PDF label. Preserve which system was cited.

## Quality and failures

Read `artifact_registry.json`, `qa/qa_report.json`, `qa/quality_assessments.jsonl`, `processing_report.json`, and `manifest.json`. Honor nonzero exits. For exit 0 plus `ok: false`, report usable but degraded/non-citation-ready artifacts. Surface issue IDs/codes and affected page/chunk scopes.

Picture-classification issue codes are `PICTURE_CLASSIFICATION_UNAVAILABLE`, `PICTURE_CLASSIFICATION_FAILED`, `PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED`, `PICTURE_CLASSIFICATION_LOW_CONFIDENCE`, `PICTURE_CLASSIFICATION_CONFLICT`, and `ENRICHMENT_ARTIFACT_MISSING_FROM_REGISTRY`. Do not invalidate unrelated text for an optional classifier failure, but do not certify an affected visual/page/chunk whose enabled classification could not be recovered or grounded.

Do not use `--overwrite` unless explicitly authorized or regenerating disposable test output. Hash-derived document directories normally make repeated inputs deterministic.

## Schemas and compatibility

New output is schema `3.0`; contracts live under `schemas/v3/`. Retained 1.0 and 2.0 schemas must remain unchanged. Semantic block/chunk IDs can change across reconciliation versions; source hash, physical page, native evidence block ID, and bounding box are stable migration anchors.

When behavior or contracts change, update README, architecture/configuration/output/citation docs, schemas, changelog, tests, and these agent instructions. Use synthetic, generated, or redistributable fixtures in committed tests.

## Privacy and local regression

Persistent artifacts omit absolute source/home and cache paths by default. Leave `record_absolute_paths: false` unless machine-local recording is explicitly requested. The immediate CLI result may contain runtime output paths.

The manual regression suite contains seven local, non-redistributable PDFs. Do not commit those inputs or their full output trees. Commit only synthetic/generated/redistributable fixtures and compact non-copyrighted observations.
