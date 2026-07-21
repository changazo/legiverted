# Architecture

Legiverted 0.4.0 is a local, deterministic PDF-processing pipeline. It has no LLM or VLM feature, generative API, hosted inference service, cloud OCR, API key, or cloud document-processing path. Docling, OCRmyPDF, Tesseract, and GROBID are optional local components; Docling picture classification is local and non-generative.

## Design principles

1. Preserve source bytes, hashes, physical pages, native text, and geometry as evidence.
2. Derive semantic structure without mutating or replacing evidence.
3. Keep every retrieval record traceable to physical pages, native block IDs, and bounding boxes.
4. Record uncertain mappings, fallback choices, incomplete extraction, and optional-component failure.
5. Keep citation-safe chunks page bounded even when cross-page continuation metadata is available.
6. Keep processing non-interactive, scriptable, path-portable, and suitable for unattended agents.

## Three-layer pipeline

```text
input PDF
  |
  v
evidence layer
  immutable source copy + SHA-256
  physical pages and internal labels
  native PyMuPDF text, spans, fonts, geometry, and physical order
  page renders, embedded rasters, vector drawings, and printed-page tokens
  |
  v
reconciled semantic layer
  complete-range Docling conversion and coverage/reliability audit
  global Docling-to-native mappings and unmatched-element records
  region-aware geometric fallback and order diagnostics
  block roles, repeated furniture, raster-risk OCR, and vector-visual regions
  source-grounded picture classifications and canonical figures/tables
  typed notes and cross-page continuations
  confidence, degradation, and unresolved-provenance records
  |
  v
retrieval layer
  native-exact and semantic page-bounded corpora
  citation-safe semantic chunks
  optional paragraph assemblies linked to page-safe segments
  document/page/chunk quality assessments and QA overlays
  manifest, processing report, and content-addressed artifact registry
```

## Evidence layer

The evidence layer is extraction-oriented and immutable after capture. It contains:

- `source/original.pdf`, `source/sha256.txt`, and PDF metadata;
- `pages_raw/page_XXXX.txt` in native physical order;
- `structured/pages.jsonl` and `structured/blocks.jsonl`, including spans, fonts, coordinates, and `physical_order_index`;
- `page_images/` renders;
- embedded image assets, raw figure/table detections, vector drawing inputs, internal PDF page labels, and complete source blocks used for printed-page-token detection.

`source/ocr_enriched.pdf`, when present, is a derived searchable copy. Region OCR is also derived evidence. Neither may overwrite `source/original.pdf`, native block text, raw page files, physical order, or evidence bounding boxes.

## Reconciled semantic layer

### Semantic mappings

Docling and native elements are reconciled with a deterministic global matcher using physical page, normalized text similarity, bounding-box overlap/proximity, element role, and sequence consistency. Mapping records live in `structured/semantic_mappings.jsonl` and explicitly represent:

- `one_to_one`;
- `one_to_many`;
- `many_to_one`;
- unresolved native evidence;
- unresolved Docling elements.

Each resolved mapping records its native and Docling IDs plus text, bounding-box, role, sequence, total scores, confidence, and reason. A semantic block links to its mapping ID and to every contributing evidence block; reconciliation never hides unmatched elements.

### Reading order

Each semantic block records both orders and their provenance:

```json
{
  "physical_order_index": 12,
  "semantic_order_index": 7,
  "semantic_order_source": "docling",
  "semantic_order_confidence": 0.95,
  "evidence_block_ids": ["P0004-B0013"],
  "evidence_bboxes": [{"x0": 72.0, "y0": 220.0, "x1": 288.0, "y1": 310.0}],
  "mapping_ids": ["P0004-MAP0007"]
}
```

The source hierarchy is:

1. `docling`, only when the page is represented by a reliable Docling conversion batch and native reconciliation meets configured thresholds;
2. `geometric_fallback`, using deterministic vertical regions and column-aware ordering;
3. `native_single_column`, when the page is reliably single-column;
4. `ocr_region`, for derived text from a detected raster region.

The fallback segments the page around full-width interruptions before ordering columns within each region. This represents titles, author blocks, full-width headings, spanning figures/tables, captions, footnotes, headers, footers, sidebars, and side stamps without a page-wide “all left, then all right” shortcut.

`structured/order_diagnostics.jsonl` explains page-local transitions with region/column identifiers, related mappings, confidence, and reason. Docling candidates must preserve region sequence, forward column progression, and vertical order inside each column. Auxiliary affiliation, caption, and footnote bands are segmented from body-column diagnostics. Only unresolved native retrieval order, low page confidence, or a concrete suspicious transition feeds reading-order QA; other unmatched enrichment remains visible in mapping metrics without silently certifying or automatically rejecting a page.

### Roles and furniture

Deterministic role classification uses geometry, recurrence, font features, neighbouring blocks, and available Docling roles. Roles include titles, authors/bylines, affiliations, abstracts, headings, body/list text, captions, table/figure text, footnotes, headers, footers, page numbers, sidebars, stamps, advertisements, and unknown text.

Repeated furniture stays in evidence and is excluded from semantic chunks by default. Chunks retain the IDs of omitted evidence so exclusion remains auditable.

### Docling coverage and reliability

Before conversion, Legiverted determines the source page count and explicitly requests the complete one-based range. `extractors/docling/coverage.json` records requested/seen/missing/unexpected pages, coverage ratio, item-provenance count, Docling version and configuration, page batches, cache provenance, and reliable/unreliable page lists.

A converter return without an exception is not enough. Optional incomplete coverage emits `DOCLING_PAGE_COVERAGE_MISMATCH` and uses deterministic fallback. Required incomplete coverage fails processing. Pages from an unreliable conversion batch cannot supply Docling reading order even when their page numbers were seen.

### Local picture classification

Picture classification is an additive Docling semantic stage. `academic` and `strict-citation` enable it; `fast` and `standard` do not. When enabled, the adapter maps `docling.classify_pictures` to `do_picture_classification`, maps `docling.picture_images_scale` to `images_scale`, and applies the same scale to the classifier's on-demand page-backend crop setting. When disabled, the resolved structural scale remains `1.0` while the requested picture scale stays in provenance/cache inputs. `generate_picture_images` and compiled classifier inference remain `false` for bounded memory and cross-platform operation.

Legiverted selects a restricted Docling pipeline and bypasses the upstream constructors that create disabled generative wrappers. It constructs only permitted page preprocessing, layout, table, reading-order, heading-hierarchy, and optional discriminative picture-classification stages. Remote services and external plugins remain disabled. Formula/code, picture-description, and generative chart stages are absent, not merely disabled after construction.

The classifier is local and non-generative. `extractors/docling/coverage.json`, processing provenance, reports, and the cache key retain the resolved options, classifier repository/revision, Docling version, requested batches, and cache hit/miss. A change in classification enablement, scale, model metadata, or another conversion setting invalidates the compatible Docling cache. Complete outputs enter the cache only after coverage and enrichment auditing succeeds.

`structured/picture_classifications.jsonl` retains stable classification IDs, Docling source element IDs, original Docling boxes/origins/character spans, converted physical-page boxes, label/score/model metadata, bidirectional raw-asset and canonical-figure links, link confidence, warnings, and explicit unresolved state. Matching uses page and geometry; insufficient evidence remains unresolved rather than fabricating an asset link.

Classification is not evidence that a picture is a scholarly figure. It is one input to the existing caption, geometry, containment, duplication, and furniture gates. Confident logo, decorative, or signature labels may support `LIKELY_PAGE_FURNITURE`, but cannot erase the raw asset or independently promote/demote a canonical figure.

### Mixed native/raster text and OCR

Raster-risk detection operates at page and region level, so a native caption cannot mask substantial text inside a screenshot. It considers image area, native-text density and overlap, visually occupied area, and screenshot/document-like geometry.

When local Tesseract is available, the selected crop is deterministically preprocessed and OCR output is stored separately in `structured/ocr_regions.jsonl`. A weak configured attempt triggers a deterministic, aspect-aware retry set. Selection combines confidence, coverage, and text consensus and cannot promote a divergent result by lowering the configured threshold. Records include every attempt summary, selected PSM/reason/score, page, bounding box, source asset/render and hash, engine/version, languages, parameters, confidence, cache key/hit, preprocessing, text, and optional word-level text/confidence/page-coordinate boxes. The cache key incorporates source-image bytes, the OCR algorithm revision, and every output-affecting setting.

`outcome`, `usable_for_semantics`, and `residual_risk` distinguish successful derived text, text already represented by overlapping native evidence, low confidence, no text, disabled OCR, and an unavailable engine. Unavailable, failed, or low-confidence OCR preserves the risk region, emits `RASTER_TEXT_RISK`, and lowers extraction/citation readiness. OCR never overwrites or duplicates native text.

### Vector visuals

PyMuPDF drawing primitives are grouped deterministically into vector-visual regions. `structured/vector_visuals.jsonl` records page geometry, drawing and primitive counts, text overlap, confidence, risk flags, and source. These records help distinguish text inside charts, diagrams, advertisements, or other drawing-heavy regions from ordinary body prose.

Vector-visual regions are separate from embedded raster assets and canonical scholarly figures. Detection does not reconstruct arbitrary vector graphics or certify their meaning; ambiguous regions remain inspectable and may carry quality warnings. Confident page-edge branding and promotional regions retain their geometry and drawing provenance with `LIKELY_PAGE_FURNITURE`, but are excluded from the canonical scholarly-figure inventory.

### Figures and tables

Raw visual assets are not scholarly-figure counts. Canonicalization retains all source assets while reconciling duplicates and shared-caption panels using page, geometry, image/perceptual hashes, figure number, caption relationships, orientation, distance, and extractor provenance. Manifests therefore distinguish `visual_asset_count` from `canonical_figure_count`.

Optional picture-classification fields on raw assets and canonical figures preserve predictions and source/link provenance. These fields are backward-compatible semantic metadata; figure membership continues to require the pre-existing visual and caption evidence.

Canonical tables preserve caption, page/geometry, source provenance, cell grid, crop, confidence, and warnings. Bundles contain JSON, Markdown, HTML with row/column spans, and CSV only when rectangular and lossless. Semantic corpora contain anchors to canonical tables. Spatial caption recovery rejects narrative references and figure captions; unresolved table captions carry `TABLE_CAPTION_ASSOCIATION_RISK` even when the grid itself is valid.

### Notes and continuations

`structured/notes.jsonl` stores evidence-linked affiliations, author notes, correspondence, equal-contribution notes, scholarly footnotes, endnotes, and unresolved notes. Native and optional local GROBID material is classified and anchored deterministically. `structured/footnotes.jsonl` remains a compatibility-oriented subset.

`structured/paragraph_assemblies.jsonl` stores optional deterministic cross-page continuations for comprehension. Each assembly retains page-safe segments, physical pages, semantic/evidence IDs, bounding boxes, source character ranges, confidence, signals, and transformations. Dehyphenation affects only assembled text. Assemblies never replace the native corpus, semantic page files, or page-safe citation chunks.

## Retrieval layer

The retrieval layer exposes two intentionally different corpora:

- `native_exact_page_bounded`: minimally transformed native extraction in physical order for quotation verification;
- `semantic_page_bounded`: deterministic reading order and normalization for search, comprehension, and embeddings.

`agent_corpus_page_bounded.*` is the semantic primary alias. `chunks/chunks_page_safe.jsonl` is derived from semantic order, never crosses a physical page, and retains semantic IDs, native evidence IDs/bounding boxes, paragraph IDs, omitted furniture, OCR links, source modes, confidence, and scoped quality. Its semantic blocks resolve onward to explicit mapping records. Picture classifications remain visual metadata and are not flattened into body text or inserted into retrieval chunks.

Semantic text and paragraph assemblies are discovery/comprehension aids. Exact quotations still require verification against native evidence, a page render, or the original PDF.

## Scoped quality model

Quality is derived at document, page, and chunk scopes. Each assessment reports:

- `structurally_valid`;
- `extraction_complete`;
- `semantic_order_reliable`;
- `citation_ready`.

Every issue has a stable issue ID, severity, quality dimension, scope, optional physical page/chunk, related IDs, message/context, structured evidence, and suggested remediation. The document result can therefore be structurally valid yet incomplete or unsuitable for citation. Exit code 0 means processing completed under policy; it can coexist with `ok: false` because `ok` mirrors document-level `citation_ready`.

Picture-classification QA uses `PICTURE_CLASSIFICATION_UNAVAILABLE`, `PICTURE_CLASSIFICATION_FAILED`, `PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED`, `PICTURE_CLASSIFICATION_LOW_CONFIDENCE`, `PICTURE_CLASSIFICATION_CONFLICT`, and `ENRICHMENT_ARTIFACT_MISSING_FROM_REGISTRY`. Consequences apply at the narrowest visual/page/chunk scope. Optional unavailability does not invalidate unrelated text; a detected visual whose enabled classification cannot be recovered or grounded is not silently certified at the affected scope. Required Docling converts requested classification-stage failure into the existing nonzero failure path while retaining safe diagnostics.

## Artifact inventory and diagnostics

`artifact_registry.json` is the portable inventory of generated artifacts. Entries use relative paths and record media type, applicable schema, record count, and SHA-256. The registry itself is intentionally not self-hashed.

Two read-only commands inspect existing schema-2.0 or schema-3.0 outputs:

```bash
legiverted inspect-page /path/to/document-output 7 --json
legiverted qa /path/to/document-output --page 7 --json
```

The page view joins evidence, semantics, mappings, order diagnostics, paragraph assemblies, chunks, OCR regions, figures, picture classifications, vector visuals, tables, notes, scoped quality, and QA issues without reprocessing the PDF.

## Path privacy

Persistent artifacts use source basename/hash, stable document ID, relative output paths, and sanitized invocation arguments by default. Absolute runtime paths may appear in the immediate CLI response so callers can locate output. `record_absolute_paths: true` opts into machine-local persistence; otherwise `ABSOLUTE_PATH_DISCLOSURE` reports a leaked source/home path.
