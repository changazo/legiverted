# Output Schema

Legiverted 0.4.0 emits directory-based output schema `3.0`, validated with Draft 2020-12 JSON Schemas under `schemas/v3/`. The picture-classification layer is an additive artifact plus optional visual metadata, so no schema-version migration is required. Retained contracts are immutable: the five root `schemas/*.schema.json` files describe schema 1.0 and the eleven files under `schemas/v2/` describe schema 2.0.

Consumers must read `schema_version` before selecting a contract. Do not combine records from different schema versions in one index without an explicit adapter.

## Schema management

Schema 3.0 has 20 contracts:

```text
artifact-registry.schema.json
canonical-figure.schema.json
canonical-table.schema.json
chunk.schema.json
docling-coverage.schema.json
manifest.schema.json
note.schema.json
ocr-region.schema.json
order-diagnostic.schema.json
page.schema.json
paragraph-assembly.schema.json
picture-classification.schema.json
processing-report.schema.json
process-result.schema.json
qa-report.schema.json
scoped-quality.schema.json
semantic-block.schema.json
semantic-mapping.schema.json
text-block.schema.json
vector-visual.schema.json
```

After an intentional model change, `make schemas` generates and canonicalizes schema 3.0 only. `make schemas-check` is read-only: it validates schema freshness and confirms that retained schema-1.0 and schema-2.0 files have not changed.

## Directory layout

```text
<document_id>/
|-- README.md
|-- artifact_registry.json
|-- manifest.json
|-- processing_report.json
|-- source/
|   |-- original.pdf
|   |-- sha256.txt
|   |-- pdf_metadata.json
|   `-- ocr_enriched.pdf                 # only when document OCR runs
|-- corpus/
|   |-- agent_corpus_page_bounded.txt    # semantic primary alias
|   |-- agent_corpus_page_bounded.md
|   |-- semantic_page_bounded.txt
|   |-- semantic_page_bounded.md
|   |-- native_exact_page_bounded.txt
|   |-- native_exact_page_bounded.md
|   `-- document_normalized.txt
|-- pages/                               # semantic page Markdown
|-- pages_semantic/                      # explicit semantic page Markdown
|-- pages_raw/                           # native physical-order text
|-- page_images/
|-- ocr_regions/                         # derived region crops
|-- figures/
|   `-- canonical/
|-- tables/
|   `-- canonical/                       # JSON/Markdown/HTML/optional CSV
|-- structured/
|   |-- pages.jsonl
|   |-- blocks.jsonl
|   |-- semantic_blocks.jsonl
|   |-- semantic_mappings.jsonl
|   |-- order_diagnostics.jsonl
|   |-- paragraph_assemblies.jsonl
|   |-- notes.jsonl
|   |-- footnotes.jsonl                  # compatibility-oriented subset
|   |-- ocr_regions.jsonl
|   |-- vector_visuals.jsonl
|   |-- embedded_images.jsonl
|   |-- visual_assets.jsonl
|   |-- picture_classifications.jsonl
|   |-- figures.jsonl
|   |-- canonical_figures.jsonl
|   |-- tables.jsonl
|   |-- canonical_tables.jsonl
|   |-- references.jsonl
|   `-- semantic_order.json
|-- chunks/chunks_page_safe.jsonl
|-- schemas/v3/
|   `-- picture-classification.schema.json # portable registered contract
|-- extractors/
|   |-- docling/
|   |   |-- document.json
|   |   |-- document.md
|   |   `-- coverage.json
|   `-- grobid/
`-- qa/
    |-- qa_report.json
    |-- quality_assessments.jsonl
    |-- suspicious_pages.jsonl
    `-- visual_overlays/
```

Optional extractor files may be empty or absent when a component is disabled or unavailable. File presence alone never proves successful or complete extraction; use the reports and coverage records.

## Run-level contracts

### `manifest.json`

The manifest is the portable persisted run contract. It records the source basename and hash, stable document ID, version/schema, resolved configuration, relative artifact paths, component status/versions, extraction counts, Docling coverage summary, and document-level quality.

Important corpus paths are:

- `exact_corpus`: native physical-order verification corpus;
- `semantic_corpus`: reconciled semantic corpus;
- `primary_corpus`: semantic agent-facing alias.

Important counts distinguish raw and reconciled concepts, including raw visual assets, classified Docling source pictures, page-local picture-classification records, unresolved picture classifications, canonical figures/tables, vector visuals, semantic mappings, order diagnostics, paragraph assemblies, notes, and scoped quality assessments. `picture_classifications` points to `structured/picture_classifications.jsonl`; its portable contract is copied to `schemas/v3/picture-classification.schema.json` and both files are hash-registered.

### `processing_report.json`

The processing report contains stage-level diagnostics, timings/status, resolved tool configuration, reconciliation summaries, counts, and document quality. Its `picture_classification` object distinguishes `configured`, `docling_enabled`, `requested`, `enabled`, `effective`, and `stage_status`, and records the resolved classifier model ID. This prevents `--no-docling`, missing model assets, and `not_applicable` from being conflated. It is an audit report, not a substitute for evidence records or `qa/qa_report.json`.

### Immediate `ProcessResult`

`process --json` writes exactly one object to stdout and identifies schema `3.0`. Runtime paths such as `output_dir`, `manifest`, and `primary_corpus` may be absolute so an orchestrator can open them. Persistent artifacts omit absolute source/home paths by default.

`ok` mirrors document-level `citation_ready`. The process exit code represents command/policy completion, so an optional degradation can produce exit code 0, usable evidence artifacts, and `ok: false`. Pre-QA failures may report `citation_ready: null`. Consumers must inspect all four quality booleans and QA issues.

### `artifact_registry.json`

The registry inventories generated artifacts with relative `path`, `media_type`, applicable `schema`, `record_count`, and `sha256`. It supports integrity checks and machine discovery without leaking runtime paths. It intentionally does not contain a hash of itself.

## Evidence records

### `structured/pages.jsonl`

One record per physical PDF page. Records include page index/number, internal and printed labels, dimensions/rotation, native and semantic text, extraction/order metadata, semantic and mapping IDs, order-diagnostic IDs, omitted furniture, embedded images, render path, and page-scoped quality.

A printed page label retains the complete source edge block plus the exact token bounding box, method, and confidence. The physical page number, PDF-internal label, and printed token are distinct citation systems.

### `structured/blocks.jsonl`

Native evidence blocks use stable IDs such as `P0007-B0014` and retain physical page, text, lines/spans, fonts, flags/colors, bounding box, and `physical_order_index`. Derived fields may reference semantic order, roles, mappings, and exclusion decisions, but native text and geometry do not change.

## Reconciled semantic records

### `structured/semantic_mappings.jsonl`

Mappings explicitly represent `one_to_one`, `one_to_many`, `many_to_one`, unresolved-native, and unresolved-Docling relationships. Records include physical page, evidence/Docling IDs, `text_score`, `bbox_score`, `role_score`, `sequence_score`, `total_score`, confidence, status, and reason. Referenced semantic/evidence records retain the underlying text and geometry. Mappings are the authoritative bridge between external structure and native evidence.

### `structured/semantic_blocks.jsonl`

Semantic blocks include both physical and semantic order, source/confidence, role/confidence, text, evidence IDs/bounding boxes, mapping IDs, Docling/OCR links, canonical figure/table links, exclusion status, and continuation metadata. OCR-derived records retain explicit OCR-region provenance and never masquerade as native evidence.

### `structured/order_diagnostics.jsonl`

Order diagnostics explain page-local regions, columns, transitions, related mapping IDs, confidence, and reasons. They support conservative `READING_ORDER_COLUMN_INTERLEAVING_RISK` warnings and visual overlays. Unresolved enrichment mappings remain persisted as audit context, but do not create an order warning unless a concrete transition or confidence diagnostic shows that retrieval order is unsafe.

### `structured/ocr_regions.jsonl`

Each raster-risk region records page/bounding box, source render or assets and hash, area/native-overlap diagnostics, screenshot classification, OCR attempt/success, engine/version/languages/parameters, confidence, text, crop, preprocessing, and cache provenance. Its open `parameters` object records deterministic retry summaries, PSM selection evidence, native-text comparison, `outcome`, `usable_for_semantics`, and `residual_risk`. When configured, `words` preserves per-token text, confidence, and page-coordinate bounding boxes.

### `structured/vector_visuals.jsonl`

Vector-visual records identify drawing-heavy regions separately from embedded raster images and canonical figures. They retain page geometry, drawing indices/counts, primitive count, area/text overlap, confidence, source, and risk flags. A detected vector region is not a complete semantic reconstruction of the graphic.

`LIKELY_PAGE_FURNITURE` identifies a vector region retained as evidence but excluded from scholarly-figure canonicalization. Multi-panel canonical figures may record `spatial_multipanel_group` when explicit subfigure references and page geometry justify grouping under one caption. `spatial_with_contained_accessory` records that a shallow legend/colorbar asset was geometrically contained by a much larger captioned figure; every member asset and bounding box remains present in the canonical record.

### Figures and tables

`embedded_images.jsonl`, `visual_assets.jsonl`, `figures.jsonl`, and `tables.jsonl` retain raw extractor findings. `canonical_figures.jsonl` groups duplicate assets and shared-caption panels while preserving source provenance. `visual_asset_count` must not be interpreted as a scholarly-figure count; use `canonical_figure_count`.

Raw visual and canonical-figure records may carry optional picture-classification predictions and classification IDs. These are semantic metadata only and do not change the evidence status of raw assets or independently establish scholarly-figure membership.

`canonical_tables.jsonl` points to bundles with caption, physical page/bounding box, extractor provenance, cell-grid JSON, Markdown, HTML preserving spans, visual crop metadata, confidence/warnings, and CSV only when the table is rectangular and lossless. Within each source-provenance record, `caption_resolution` is `docling_explicit`, `spatial_table_caption`, or `null`. A nearby `Figure` caption suppresses the false canonical table instead of persisting `spatial_figure_caption`. Unresolved captions carry `TABLE_CAPTION_ASSOCIATION_RISK`.

### `structured/picture_classifications.jsonl`

Each local Docling classification record contains schema/classification ID, physical page, the original Docling box/origin/character span plus its converted physical-page box, source element ID, ordered label/score/classifier predictions, optional raw-asset and canonical-figure links, link confidence, explicit provenance resolution, and warnings. Linked raw/canonical records carry optional classification IDs for reverse lookup. Stable IDs use deterministic page-local ordering. Insufficient page/geometry evidence remains unresolved; Legiverted does not invent a native asset or figure link.

The classifier label is not proof that an asset is a scholarly figure. Furniture-like labels can support the existing caption, geometry, containment, duplication, and page-furniture gates, but all source assets remain retained. The artifact is registered with relative path, `application/x-ndjson`, `schemas/v3/picture-classification.schema.json`, record count, and SHA-256.

### `structured/notes.jsonl`

Typed note records classify affiliations, author notes, correspondence, equal-contribution notes, scholarly footnotes, endnotes, and unknown notes. They can link native evidence and local GROBID identifiers to physical page, bounding box, anchor, confidence, and unresolved reason. `footnotes.jsonl` remains for compatibility; new consumers should use `notes.jsonl`.

### `structured/paragraph_assemblies.jsonl`

Optional cross-page assemblies include ordered page-safe segments, semantic/evidence IDs, bounding boxes, text/source character ranges, continuation flags, confidence, signals, and transformations. They aid comprehension only. They do not replace page-bounded corpora or chunks and must not be used as the sole citation source.

## Page-bounded corpora and chunks

`native_exact_page_bounded.*` preserves minimally transformed native extraction in physical order. `semantic_page_bounded.*` uses reconciled reading order and excludes repeated furniture by default. `agent_corpus_page_bounded.*` is the semantic primary alias.

Every corpus retains explicit `PDF_PAGE_START`/`PDF_PAGE_END` markers. `chunks/chunks_page_safe.jsonl` is built from semantic order and belongs to exactly one physical page. A chunk retains semantic block IDs, native block IDs/bounding boxes, paragraph identifiers, omitted furniture, OCR links, source modes, confidence, source character ranges, and chunk-scoped quality. Mapping records are reached through the referenced semantic blocks. Schema validation rejects foreign-page evidence references.

## Scoped QA

`qa/qa_report.json` reports document quality and structured issues. `qa/quality_assessments.jsonl` adds page- and chunk-scoped assessments. All scopes distinguish:

```json
{
  "structurally_valid": true,
  "extraction_complete": false,
  "semantic_order_reliable": false,
  "citation_ready": false
}
```

Issues have stable `issue_id`, `severity`, `dimension`, `scope`, optional page/chunk, related block/asset/mapping IDs, message/context, structured evidence, and suggested remediation. Important codes include:

```text
READING_ORDER_COLUMN_INTERLEAVING_RISK
DOCLING_PAGE_COVERAGE_MISMATCH
RASTER_TEXT_RISK
FIGURE_DUPLICATE_RISK
FIGURE_CAPTION_ASSOCIATION_RISK
TABLE_STRUCTURE_MISSING
TABLE_CAPTION_ASSOCIATION_RISK
SEMANTIC_CHUNK_FURNITURE_CONTAMINATION
ABSOLUTE_PATH_DISCLOSURE
PICTURE_CLASSIFICATION_UNAVAILABLE
PICTURE_CLASSIFICATION_FAILED
PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED
PICTURE_CLASSIFICATION_LOW_CONFIDENCE
PICTURE_CLASSIFICATION_CONFLICT
ENRICHMENT_ARTIFACT_MISSING_FROM_REGISTRY
```

Picture-classification issues are scoped to the affected visual and page/chunk whenever possible. An optional classifier failure does not invalidate unrelated text. When an enabled stage detects a relevant picture but cannot classify or ground it reliably, the affected scope is not silently marked extraction-complete or citation-ready. Required Docling uses the existing nonzero failure mechanism.

## Docling coverage

`extractors/docling/coverage.json` records physical/requested/seen/missing/unexpected pages, ratio, per-page completion, item-provenance count, conversion status/error, version/configuration, requested batches, reliable/unreliable pages, picture-classification stage status, classifier repository/revision, and cache key/hit. Only reliable pages may use Docling reading order.

Incomplete optional coverage warns and uses deterministic fallback. Incomplete required coverage fails with a nonzero exit; a converter returning without raising is never sufficient evidence of complete coverage.

## Read-only diagnostic payloads

`inspect-page OUTPUT_DIR PAGE --json` joins one physical page's evidence blocks, semantic blocks, mappings, order diagnostics, paragraph assemblies, chunks, OCR regions, figures, picture classifications, vector visuals, tables, notes, scoped quality, and QA issues. `qa OUTPUT_DIR [--page PAGE] --json` returns document/page quality, counts, and filtered issues. Both commands accept existing schema-2.0 and schema-3.0 output directories and do not reprocess the PDF.

## Compatibility within schema 3.0

The v0.4.0 classification layer is additive. Existing schema-3.0 consumers may ignore `structured/picture_classifications.jsonl`, the manifest classification counts/path, and optional fields on visual records. Native evidence, corpora, page-safe chunks, prior artifact names, quality semantics, and schema version remain unchanged. Consumers that want the new metadata should feature-detect the registered artifact rather than infer classification success from Docling file presence. Formula/code artifacts and configuration flags are intentionally absent.

## Migration from schema 2.0 to 3.0

Schema 3.0 is intentionally breaking. Consumers migrating from 2.0 should:

1. require both result and manifest `schema_version == "3.0"`, then select `schemas/v3/`;
2. ingest `semantic_mappings.jsonl` instead of inferring Docling/native relationships from block-local fields;
3. ingest `order_diagnostics.jsonl` and scoped quality rather than treating one document boolean as sufficient for every page/chunk;
4. accept stable issue IDs, dimensions, scopes, optional chunk IDs, and structured evidence in QA issues;
5. treat `paragraph_assemblies.jsonl` as optional comprehension metadata while keeping citation retrieval page bounded;
6. use `notes.jsonl` for typed notes and retain `footnotes.jsonl` only as a compatibility subset;
7. account for OCR preprocessing/cache fields and optional word boxes;
8. keep vector visuals separate from raster assets and canonical scholarly figures;
9. use `artifact_registry.json` for portable artifact discovery and integrity checks;
10. allow semantic block/chunk IDs to change when improved reconciliation changes reading order.

Stable migration anchors are source SHA-256, physical page, native evidence block ID, and native bounding box. Re-index semantic records and chunks; do not join old and new semantic IDs by position.

Schema 3.0 does not alter the central citation rule: discover in semantic output, then verify exact language against native evidence or the rendered/original page.

## Migration from schema 1.0

Schema 2.0 introduced the evidence/semantic split, dual corpora, page-safe semantic chunks, canonical visuals/tables, complete-range Docling coverage, and four document-quality booleans. A schema-1.0 consumer must first adopt those semantics, then apply the 2.0-to-3.0 changes above. Do not infer compatibility from similar filenames.
