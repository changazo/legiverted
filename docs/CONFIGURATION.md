# Configuration

Legiverted selects a built-in profile and then merges an optional YAML override over it. Configuration is strict: unknown or misspelled keys are rejected rather than ignored.

```bash
legiverted process /path/to/input.pdf \
  --output-root /path/to/output \
  --profile strict-citation \
  --config /path/to/override.yaml \
  --json
```

The resolved configuration is persisted in the manifest and processing report. It contains no API-key field and cannot enable an LLM, VLM, hosted inference service, cloud OCR, or generative feature. Docling picture classification is local and non-generative; remote services and external plugins remain disabled.

## Profiles

| Profile | Semantic order | Raster OCR | Docling | Picture classification | GROBID | Typical use |
|---|---|---|---|---:|---|---|
| `fast` | deterministic geometry | disabled | disabled | off | disabled | Quick born-digital extraction |
| `standard` | reliable Docling or geometry | automatic | optional local | off | disabled | General PDFs |
| `academic` | reliable Docling or geometry | automatic | optional local | on | optional local | Scholarly structure and bibliography |
| `strict-citation` | stricter mapping/order thresholds | automatic | optional local | on | optional local | Page-level verification and audit |

“Optional” means a missing/incomplete component is recorded and deterministic fallback continues when allowed. It does not mean quality remains certified. Set `required: true` when a component must succeed under the run policy.

## Complete example

The example below shows every schema-3.0 configuration key. Values are illustrative; start from a built-in profile and override only deliberate changes.

```yaml
profile: strict-citation
render_pages: true
render_dpi: 240
extract_embedded_images: true
write_raw_pages: true
write_page_markdown: true
write_blocks: true
chunk_max_chars: 3800
record_absolute_paths: false

ocr:
  enabled: true
  mode: auto                 # never | auto | always
  languages: [eng, spa]
  min_chars_per_page: 30
  max_low_text_page_ratio: 0.20
  raster_regions: true
  raster_min_area_ratio: 0.05
  raster_max_overlapping_native_chars: 160
  raster_min_pixel_area: 90000
  raster_min_confidence: 60.0
  raster_psm: 6
  preprocess: true
  preprocess_scale: 1.5
  preprocess_autocontrast: true
  preprocess_sharpen: true
  keep_word_boxes: true
  cache_enabled: true

docling:
  enabled: true
  required: false
  page_batch_size: 1
  cache_enabled: true
  classify_pictures: true
  picture_images_scale: 2.0

semantic:
  enabled: true
  prefer_docling: true
  exclude_furniture: true
  minimum_docling_mapping_ratio: 0.70
  minimum_block_order_confidence: 0.70
  minimum_page_order_confidence: 0.70
  include_figure_text_in_chunks: false
  include_raster_text_in_chunks: true
  cross_page_assemblies: true
  minimum_continuation_confidence: 0.72

grobid:
  enabled: true
  required: false
  url: http://localhost:8070
  timeout_seconds: 300
  consolidate_header: 0
  consolidate_citations: 0

normalization:
  unicode_form: NFC
  replace_nonbreaking_spaces: true
  remove_control_characters: true
  dehyphenate_within_page: false

qa:
  fail_on_error: true
  warn_on_empty_page: true
  replacement_character_threshold: 1
  minimum_page_order_confidence: 0.70
  require_complete_provenance: true
```

## OCR settings

`mode: auto` applies conservative page-level document OCR diagnostics and region-level raster-text detection. `raster_regions` is required to detect mixed pages whose native captions coexist with text-bearing screenshots. A risk remains explicit when OCR is unavailable, fails, or falls below `raster_min_confidence`.

Preprocessing is deterministic: scale, grayscale/autocontrast, and sharpening settings are recorded. If the configured PSM is weak, an aspect-aware set of local PSM retries is evaluated using confidence, coverage, and text consensus; the configured confidence threshold is never lowered to certify a divergent result. `keep_word_boxes` stores Tesseract word text, confidence, and page-coordinate boxes. `cache_enabled` uses a content key derived from source bytes, engine/version, languages, PSM candidates, preprocessing, and the OCR algorithm revision. Changing any output-affecting input prevents incompatible cache reuse.

OCR output supplements semantics and never overwrites native text. Disabling OCR can be operationally useful, but it does not clear raster-risk QA.

## Docling settings

Legiverted determines the physical page count before conversion and requests the full one-based page range. `page_batch_size` controls deterministic conversion batches and can help isolate failures; it does not relax coverage requirements. `cache_enabled` reuses only compatible complete conversions.

`required: false` permits geometric fallback and emits `DOCLING_PAGE_COVERAGE_MISMATCH` for incomplete coverage. `required: true` makes incomplete or unavailable Docling a nonzero processing failure. Presence is distinct from reliability: pages from an unreliable batch cannot provide semantic order.

The picture-classification keys map to the pinned Docling 2.113 pipeline:

| Legiverted key | Docling option | Meaning |
|---|---|---|
| `classify_pictures` | `do_picture_classification` | Add local semantic labels to picture items. |
| `picture_images_scale` | `images_scale` plus classifier crop scale when classification is enabled | Set the on-demand local classifier crop/page-processing scale; accepted range is `0.5` through `4.0`. |

Docling 2.113's picture classifier consumes page-backend crops directly. When classification is enabled, Legiverted applies `picture_images_scale` to both the global Docling image scale and the classifier's effective crop scale. When it is disabled, the resolved structural scale stays at Docling's historical `1.0` so `fast`/`standard` do not pay the higher raster cost; the requested picture scale is still recorded and cache-keyed. `generate_picture_images` remains `false`, avoiding retained intermediate images. Compiled classifier inference is forced off so classification does not require a platform C/C++ compiler. If a future supported Docling API changes these contracts, the adapter must resolve and record the new settings explicitly. Remote services and external plugins are always disabled.

Formula and code enrichment are outside the v0.4.0 scope because their supported Docling implementation is VLM-backed: `do_formula_enrichment` and `do_code_enrichment` are forced `false`, their stages are omitted from Legiverted's restricted pipeline, there are no user-configurable formula/code flags, and no formula/code canonical layers are emitted. Picture-description and generative chart stages are also omitted. Unknown configuration keys are rejected rather than silently enabling those paths.

The picture classifier is local and non-generative. Its model weights may require a one-time download, but PDF content is not sent to a hosted model or API. Legiverted pins the supported classifier to an immutable snapshot rather than the repository's moving `main` reference. Coverage records, processing provenance, records, and reports include the resolved pipeline options plus classifier repository/snapshot metadata. The Docling cache key includes `classify_pictures`, `picture_images_scale`, the pinned Docling version, and the resolved conversion/model configuration; changing any of them invalidates the cache.

An enabled stage reports `success`, `not_applicable`, `unavailable`, or failure diagnostics based on detected and completed source elements. Optional failures preserve native evidence and produce degraded scoped quality where relevant. With `required: true`, failure of a requested enrichment is a processing failure, with safe partial diagnostics retained.

## Semantic settings

- `minimum_docling_mapping_ratio` controls whether enough native evidence reconciles to use Docling order.
- `minimum_block_order_confidence` and `minimum_page_order_confidence` gate order reliability at their scopes.
- `exclude_furniture` retains headers, footers, page numbers, and stamps in evidence while omitting them from semantic chunks.
- figure text is excluded from chunks by default to avoid chart/diagram contamination;
- successful raster OCR text is included by default with explicit provenance;
- cross-page assemblies are optional comprehension aids and never change page-safe chunks;
- `minimum_continuation_confidence` controls deterministic paragraph joining.

Do not lower thresholds merely to suppress warnings. Preserve the risk and inspect mappings/diagnostics when a page remains uncertain.

## GROBID settings

The bundled service is local at `http://localhost:8070`. Consolidation defaults to zero to avoid external metadata lookups. If `required: false`, an unavailable service is recorded and processing can continue. If `required: true`, availability/extraction is part of the run policy.

Use `--no-grobid` when starting the local service is outside task scope. Do not point `url` to a remote service when the document must remain local.

## Normalization and evidence

Normalization only affects derived semantic/retrieval text. It cannot alter native blocks, raw pages, the original PDF, hashes, or coordinates. Within-page dehyphenation is disabled by default. Cross-page assembly transformations are separately recorded and do not mutate page-safe segments.

## QA and privacy

`fail_on_error` controls whether mandatory QA errors produce a failure exit. It does not turn warnings into success. `require_complete_provenance` enforces semantic/chunk evidence links. The semantic and QA page-order thresholds should normally remain aligned.

Keep `record_absolute_paths: false` for portable output. The immediate CLI response may expose absolute runtime output paths, but persistent artifacts use relative paths and sanitized invocation arguments. Enabling the setting is an explicit opt-in to machine-local path disclosure.

## CLI overrides

The process CLI offers operational overrides:

```text
--no-ocr
--no-docling
--no-grobid
--grobid-url URL
```

They are applied after profile/config loading. A required component cannot be silently disabled to obtain a passing run. Always inspect `manifest.json`, `processing_report.json`, Docling coverage, and QA after using an override.
