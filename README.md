# Legiverted

**Deterministic, page-grounded processing of research PDFs for humans and AI agents.**

[![CI](https://github.com/changazo/legiverted/actions/workflows/ci.yml/badge.svg)](https://github.com/changazo/legiverted/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Legiverted turns a research PDF into a reproducible directory designed for retrieval, quotation, audit, and downstream agent use. It separates immutable native evidence from deterministic semantic reconciliation and agent-facing retrieval. The output preserves physical PDF page boundaries, stable block identifiers, page labels, printed page tokens, coordinates, raw page text, page renders, reconciled reading order, local OCR regions, canonical figures and tables, local Docling picture classifications, page-safe chunks, truthful QA states, and complete processing provenance.

Legiverted contains **no LLM or VLM feature**. It does not require an API key, does not send documents to a model provider, and does not use generative rewriting in the canonical extraction path.

## Why Legiverted exists

Typical PDF-to-text conversion optimizes for readable prose. That is not enough when an AI assistant must:

- quote a paper exactly;
- state which physical PDF page contains a passage;
- distinguish the PDF's internal label from a printed journal page number;
- recover the source block and bounding box;
- inspect the rendered page when extraction is suspicious;
- avoid chunks that silently cross page boundaries;
- reproduce the same processing run later.

Legiverted treats the PDF as evidence. Semantic reading order is useful, but `source/original.pdf`, native blocks, and page renders remain the source of truth.

## Core guarantees

- The input PDF is copied unchanged to `source/original.pdf` and hashed with SHA-256.
- Every physical page has explicit `PDF_PAGE_START` and `PDF_PAGE_END` markers.
- Every extracted text block receives a stable ID such as `P0007-B0014`.
- Citation-safe chunks never cross a physical PDF page.
- Native physical order and reconciled semantic order are stored separately and linked by block IDs and bounding boxes.
- Docling/native groupings and reading-order decisions are persisted as explicit mappings and diagnostics.
- Exact/native and semantic page-bounded corpora are both emitted; neither obscures the other.
- Raw text, normalized text, semantic text, coordinates, page renders, and QA results remain separately available.
- Optional document OCR creates `source/ocr_enriched.pdf`; region OCR creates derived records. Neither replaces original/native text.
- Docling coverage, semantic-order confidence, unresolved mappings, and optional enrichment failures are explicit.
- QA distinguishes structural validity, extraction completeness, semantic-order reliability, and citation readiness.
- Quality is assessed at document, page, and chunk scopes; optional cross-page assemblies retain page-safe source segments.
- A content-addressed artifact registry records portable paths, media types, schemas, counts, and hashes.
- Persistent artifacts omit absolute source/home paths by default.
- The CLI is non-interactive and can emit one JSON object for reliable agent orchestration.

## Quick start

Prerequisites:

- Python 3.11 or newer;
- [uv](https://docs.astral.sh/uv/) for environment and command management;
- Docker only when using the optional local GROBID service;
- OCR system packages when processing scanned PDFs or text-bearing raster regions.

### Core installation

The core pipeline uses PyMuPDF and pypdf. It is sufficient for digitally generated PDFs with a usable text layer.

```bash
git clone https://github.com/changazo/legiverted.git
cd legiverted
uv sync --no-dev
uv run legiverted doctor
```

Process a PDF:

```bash
uv run legiverted process /absolute/path/to/paper.pdf \
  --output-root /absolute/path/to/processed \
  --profile fast
```

### Full local installation

The full installation adds Docling and OCRmyPDF. GROBID runs as a separate local Docker service.

Linux or macOS:

```bash
./scripts/install_full.sh
docker compose up -d grobid
uv run legiverted doctor
```

Windows PowerShell:

```powershell
./scripts/install_full.ps1
docker compose up -d grobid
uv run legiverted doctor
```

Then run the academic profile:

```bash
uv run legiverted process /absolute/path/to/paper.pdf \
  --output-root /absolute/path/to/processed \
  --profile academic
```

The first Docling run may download local model artifacts. No document content is sent to a hosted LLM or generative API.

## Agent-friendly invocation

Codex, Claude Code, a shell agent, or another assistant can invoke Legiverted from any working directory. The input PDF does not need to be inside the repository.

```bash
uv --project /absolute/path/to/legiverted run legiverted process \
  /another/location/research-paper.pdf \
  --output-root /another/location/processed-papers \
  --profile strict-citation \
  --json
```

Successful stdout:

```json
{
  "schema_version": "3.0",
  "document_id": "research-paper__9f3f0fa1e2c8",
  "error": null,
  "exit_code": 0,
  "manifest": "/another/location/processed-papers/research-paper__9f3f0fa1e2c8/manifest.json",
  "ok": true,
  "output_dir": "/another/location/processed-papers/research-paper__9f3f0fa1e2c8",
  "page_count": 20,
  "primary_corpus": "/another/location/processed-papers/research-paper__9f3f0fa1e2c8/corpus/agent_corpus_page_bounded.txt",
  "structurally_valid": true,
  "extraction_complete": true,
  "semantic_order_reliable": true,
  "citation_ready": true,
  "warning_count": 0
}
```

`--json` writes exactly one JSON object to stdout. Human-readable diagnostics and progress messages go to stderr. In schema 3.0, `ok` mirrors document-level `citation_ready`; an optional/degraded run can therefore return exit code 0 with `ok: false` and usable evidence outputs. The exit code reports command completion, while scoped document/page/chunk quality reports content readiness. See [Agent usage](docs/AGENT_USAGE.md), [Configuration](docs/CONFIGURATION.md), and [AGENTS.md](AGENTS.md).

Repository wrappers are available when an agent should not construct the full command itself:

```bash
./scripts/process_pdf.sh /path/to/paper.pdf /path/to/processed strict-citation
```

```powershell
./scripts/process_pdf.ps1 C:\papers\paper.pdf C:\processed strict-citation
```

```bash
python scripts/process_pdf.py /path/to/paper.pdf /path/to/processed \
  --repo /absolute/path/to/legiverted \
  --profile strict-citation
```

All wrappers resolve the input and output paths before invoking the CLI and preserve its exit code.

## Output layout

```text
processed/
`-- paper-name__<sha256-prefix>/
    |-- README.md
    |-- artifact_registry.json
    |-- manifest.json
    |-- processing_report.json
    |-- source/
    |   |-- original.pdf
    |   |-- sha256.txt
    |   |-- pdf_metadata.json
    |   `-- ocr_enriched.pdf          # only when document OCR runs
    |-- corpus/
    |   |-- agent_corpus_page_bounded.txt
    |   |-- semantic_page_bounded.txt
    |   |-- native_exact_page_bounded.txt
    |   `-- document_normalized.txt
    |-- pages/
    |-- pages_semantic/
    |-- pages_raw/
    |-- page_images/
    |-- ocr_regions/
    |-- figures/
    |   `-- canonical/
    |-- tables/
    |   `-- canonical/
    |-- structured/
    |   |-- pages.jsonl
    |   |-- blocks.jsonl
    |   |-- semantic_blocks.jsonl
    |   |-- semantic_mappings.jsonl
    |   |-- order_diagnostics.jsonl
    |   |-- paragraph_assemblies.jsonl
    |   |-- notes.jsonl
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
    |   |-- footnotes.jsonl
    |   `-- semantic_order.json
    |-- chunks/chunks_page_safe.jsonl
    |-- extractors/
    |   |-- docling/coverage.json
    |   `-- grobid/
    |-- qa/
    |   |-- qa_report.json
    |   |-- quality_assessments.jsonl
    |   |-- suspicious_pages.jsonl
    |   `-- visual_overlays/
    `-- logs/
```

The schema-3.0 contract and migration notes are documented in [Output Schema](docs/OUTPUT_SCHEMA.md). Retained 1.0 contracts remain at [`schemas/`](schemas/) and 2.0 contracts under [`schemas/v2/`](schemas/v2/); current contracts live under [`schemas/v3/`](schemas/v3/). `make schemas` generates/canonicalizes schema 3.0 only. `make schemas-check` validates freshness and proves retained contracts were not modified.

## Page boundaries

The primary corpus uses explicit, parseable delimiters:

```text
<<<PDF_PAGE_START
document_id=sample-document__abc123
pdf_page_index=6
pdf_page_number=7
pdf_page_label=7
printed_page_label=82238
printed_page_label_confidence=0.970
extraction_source=native
>>>

[P0007-S0011 evidence=['P0007-B0014'] bboxes=[[72.0, 221.4, 518.2, 294.6]] order=10 source=docling confidence=0.950 role=body]
Text from the page...

<<<PDF_PAGE_END
document_id=sample-document__abc123
pdf_page_number=7
printed_page_label=82238
>>>
```

Legiverted distinguishes four concepts:

1. `pdf_page_index`: zero-based position inside the file.
2. `pdf_page_number`: one-based physical page position.
3. `pdf_page_label`: internal PDF page label, when available.
4. `printed_page_label`: conservatively detected header/footer number, with source, bounding box, and confidence.

This is the semantic corpus form. `native_exact_page_bounded.*` retains native physical order and native block markers for verification.

## Processing profiles

| Profile | Evidence | Semantic reconciliation | Raster regions | Docling | Picture classification | GROBID | Intended use |
|---|---:|---:|---:|---:|---:|---:|---|
| `fast` | yes | deterministic geometry | no | no | off | no | Fast local extraction of born-digital PDFs |
| `standard` | yes | Docling/geometry | automatic | optional | off | no | General document processing |
| `academic` | yes | Docling/geometry | automatic | optional | on | optional local service | Research papers and bibliographies |
| `strict-citation` | yes | Docling/geometry with stricter confidence | automatic | optional | on | optional local service | Quotation and page-level audit |

"Optional" means the profile attempts the local component when installed or reachable, records its status and coverage, and continues through a deterministic fallback when allowed. A custom YAML configuration can mark a component as required.

```bash
uv run legiverted process paper.pdf \
  --profile academic \
  --config my-overrides.yaml
```

Example override:

```yaml
record_absolute_paths: false
ocr:
  languages: [eng, spa]
  raster_regions: true
  raster_min_area_ratio: 0.05
  raster_min_confidence: 60.0
docling:
  required: true
  page_batch_size: 1
  cache_enabled: true
  classify_pictures: true
  picture_images_scale: 2.0
semantic:
  prefer_docling: true
  exclude_furniture: true
  minimum_docling_mapping_ratio: 0.70
  minimum_block_order_confidence: 0.70
  minimum_page_order_confidence: 0.70
  cross_page_assemblies: true
  minimum_continuation_confidence: 0.72
grobid:
  required: true
  url: http://localhost:8070
```

Configuration rejects unknown keys. OCR preprocessing, word boxes, content-addressed OCR/Docling caches, continuation thresholds, and QA policy are configurable; see the [complete configuration reference](docs/CONFIGURATION.md).

## Three processing layers

Legiverted does not move directly from raw PyMuPDF blocks to retrieval chunks:

1. The **evidence layer** preserves the original/hash, native text, physical order, spans/fonts, bounding boxes, embedded assets, internal labels, and page renders.
2. The **reconciled semantic layer** combines reliable Docling structure with global page/geometry/text/role mappings, or uses a region-aware geometric fallback. It persists mapping/order diagnostics, roles and furniture, raster OCR, vector-visual regions, local picture classifications, canonical figures/tables, typed notes, and optional paragraph continuations.
3. The **retrieval layer** emits dual corpora, semantic page-safe chunks, optional cross-page assemblies, citation metadata, scoped quality, and an artifact registry.

Extractor responsibilities remain separate:

- **pypdf**: metadata and internal page labels.
- **PyMuPDF**: physical/native pages, text blocks, spans, fonts, bounding boxes, embedded raster images, and page renders.
- **OCRmyPDF and Tesseract**: optional local document/region OCR derivatives; native text is never overwritten.
- **Docling**: optional local structure, reading order, figure/table materialization, and non-generative picture classification, with full-page-range provenance audit.
- **GROBID**: optional local TEI, bibliography, and note extraction for academic documents.

Docling and GROBID raw outputs remain under `extractors/`. See [Architecture](docs/ARCHITECTURE.md).

## Semantic reading order and furniture

Each reconciled block records physical and semantic indices, a source (`docling`, `geometric_fallback`, `native_single_column`, or `ocr_region`), confidence, role, evidence IDs/bounding boxes, mapping IDs, and any Docling/OCR/figure/table/continuation links. `structured/semantic_mappings.jsonl` explicitly represents one-to-one, one-to-many, many-to-one, and unresolved relationships. Unresolved enrichment mappings remain visible for audit but only concrete sequence diagnostics or confidence failures lower semantic-order readiness. `structured/order_diagnostics.jsonl` explains those region/column transitions and uncertainties.

Docling order is accepted only on a represented, reliable, sufficiently mapped page whose region sequence, column direction, and vertical order inside each column are monotonic. Otherwise the deterministic fallback segments vertical regions around full-width interruptions and completes a column within each region before moving to the next. Deferred footnotes, affiliations, captions, and other auxiliary bands are diagnosed separately from scholarly body-column transitions.

Repeated running headers, footers, page numbers, and side stamps remain in raw evidence but are excluded from semantic chunks by default. Uncertain ordering emits `READING_ORDER_COLUMN_INTERLEAVING_RISK` instead of silently certifying the page.

## Docling coverage

Legiverted determines the physical page count before conversion, explicitly requests the full one-based range, and derives represented pages from Docling item provenance. `extractors/docling/coverage.json` records requested/seen/missing/unexpected pages, coverage ratio, batches, reliable/unreliable pages, version, conversion status, configuration, and content-addressed cache provenance.

Incomplete optional coverage emits `DOCLING_PAGE_COVERAGE_MISMATCH` and falls back geometrically. If Docling is marked `required: true`, incomplete coverage fails with a nonzero exit.

### Local picture classification

The `academic` and `strict-citation` profiles enable Docling's local, non-generative picture classifier; `fast` and `standard` keep it disabled. Custom YAML can set `docling.classify_pictures` and `docling.picture_images_scale` independently. With pinned Docling 2.113, classification uses page-backend crops at the configured scale, so `generate_picture_images` remains `false` and large intermediate images are not retained. Compiled classifier inference is disabled for portable Windows/Linux/macOS operation.

Legiverted selects a restricted Docling pipeline that constructs only the permitted layout, table, reading-order, hierarchy, and optional picture-classification stages. It bypasses Docling's constructors for disabled generative enrichments rather than relying only on `enabled: false` flags.

`structured/picture_classifications.jsonl` stores each Docling source element ID, physical page and converted bounding box, predicted label/score, resolved classifier repository/revision identifier, linked raw asset and canonical figure when resolvable, link confidence, warnings, and explicit unresolved state. The same optional metadata can appear on raw visual and canonical-figure records. Labels such as chart, diagram, photograph, logo, signature, or decorative image are semantic signals only: classification alone cannot promote an asset to a scholarly figure. A confident furniture-like label may support existing caption, geometry, containment, duplication, and page-furniture gates, but the raw asset is never erased.

Remote services and external plugins remain disabled. Classifier weights may require one initial download, but document content is not sent to an API or hosted inference service. The supported classifier is pinned to an immutable model snapshot; its repository, snapshot revision, configuration, and effective settings appear in Docling coverage, processing provenance, reports, records, and the content-addressed cache key.

Formula/code enrichment is not part of v0.4.0 because the supported Docling implementation is VLM-backed: `do_formula_enrichment` and `do_code_enrichment` are forced `false`, their stages are omitted from Legiverted's restricted pipeline, and they have no supported YAML keys or derived canonical layers. Picture descriptions and generative chart extraction are likewise disabled and omitted.

## Figures and tables

Raw visual assets and scholarly figures are separate concepts: one figure found by multiple extractors, or several panels governed by one caption, can become one canonical figure while retaining every source asset. Use `visual_asset_count` for extractor assets and `canonical_figure_count` for scholarly figures.

Picture classification contributes optional semantic metadata to this reconciliation but never overrides the existing scholarly-figure gates. Conflicting, low-confidence, or unlinked classifications remain explicit QA findings rather than silently changing a figure decision.

Vertical panels are grouped only when an explicit subfigure caption, alignment, proximity, and orientation agree; the canonical record reports `spatial_multipanel_group`. Drawing-heavy page branding or promotional regions remain raw vector evidence with `LIKELY_PAGE_FURNITURE` and are not promoted to scholarly figures merely because they are large.

A shallow legend or colorbar emitted as a separate raster may join a much larger containing figure only when containment, relative size, shape, and caption evidence agree; this is recorded as `spatial_with_contained_accessory`. Nearby external logos fail the containment gate and remain unassigned raw evidence, with an association warning when extractor metadata still claims the caption.

Canonical tables retain caption, page/bounding box, extractor provenance, cell grid, crop, confidence, and warnings. They export JSON, Markdown, HTML with spans, and CSV only when rectangular and lossless. Semantic corpora include anchors to the canonical bundles.

When Docling does not link a table caption directly, Legiverted may resolve a nearby caption using page-local geometry, orientation, distance, and a strict `Table`-caption pattern. Narrative references and `Figure` captions are rejected. A table with a valid grid but no reliable caption emits `TABLE_CAPTION_ASSOCIATION_RISK` separately from `TABLE_STRUCTURE_MISSING`.

Drawing-heavy vector regions are recorded separately in `structured/vector_visuals.jsonl`. Detection helps keep chart, diagram, and advertisement text from contaminating ordinary chunks, but does not equate every vector region with a scholarly figure or reconstruct arbitrary graphics.

## Citation workflow

For a quotation-capable agent:

1. Search `chunks/chunks_page_safe.jsonl`.
2. Read the matching physical page, semantic IDs, evidence `block_ids`, bounding boxes, source modes, confidence, and OCR-region links.
3. Resolve semantic records in `structured/semantic_blocks.jsonl` and native evidence in `structured/blocks.jsonl`.
4. Verify exact text against `corpus/native_exact_page_bounded.*` or `pages_raw/page_XXXX.txt`.
5. Inspect `page_images/page_XXXX.png` or `source/original.pdf` for punctuation, glyphs, equations, and layout.
6. Inspect page/chunk quality and relevant issue IDs.
7. Cite the appropriate physical page, internal label, or printed page token explicitly.

The semantic page-safe chunk file is a retrieval index, not a replacement for source verification. OCR-derived text and cross-page paragraph assemblies must be checked against their page-safe source regions before being quoted as exact. See the full [Citation Workflow](docs/CITATION_WORKFLOW.md).

Read-only commands join the relevant records without reprocessing:

```bash
uv run legiverted inspect-page /path/to/document-output 7 --json
uv run legiverted qa /path/to/document-output --page 7 --json
```

## CLI reference

```text
legiverted process INPUT_PDF [OPTIONS]
legiverted inspect-page OUTPUT_DIR PAGE [--json]
legiverted qa OUTPUT_DIR [--page INTEGER] [--json]
legiverted doctor [OPTIONS]
legiverted version
```

Important `process` options:

```text
--output-root PATH
--profile fast|standard|academic|strict-citation
--config PATH
--document-id TEXT
--overwrite
--json
--no-ocr
--no-docling
--no-grobid
--grobid-url URL
```

Exit codes:

| Code | Meaning |
|---:|---|
| 0 | Success |
| 2 | Invalid input or output path |
| 3 | Required optional dependency unavailable |
| 4 | Processing failure |
| 5 | Mandatory QA invariant failed |
| 10 | Unexpected internal error |

## GROBID

Start the pinned local GROBID service:

```bash
docker compose up -d grobid
```

Check it:

```bash
uv run legiverted doctor --grobid-url http://localhost:8070
```

Stop it:

```bash
docker compose down
```

The default service is local-only. Bibliographic consolidation is disabled by default, avoiding external Crossref calls from GROBID.

## OCR

Document OCR uses conservative native-text diagnostics. When triggered, OCRmyPDF produces a searchable derivative. Region-level detection finds screenshot/document-like raster areas with little overlapping native text, including mixed pages where a native caption would defeat a page-character threshold and wide text-bearing strips that occupy at least 5% of the page by default. Local Tesseract output is stored as a derived region linked to its page, bounding box, source asset/render and hash, engine/version, languages, parameters, preprocessing, confidence, and content-addressed cache provenance. Optional word records retain text, confidence, and page-coordinate boxes.

If the configured page-segmentation mode is weak, Legiverted retries a deterministic, aspect-aware set of local Tesseract modes and selects an attempt only when confidence, text coverage, and cross-attempt consensus support it. The record persists every attempt summary, the selected mode and score, an explicit `outcome`, `usable_for_semantics`, and `residual_risk`. OCR that duplicates native text can resolve the visual risk without being inserted into the semantic corpus a second time.

Neither document OCR nor region OCR replaces `source/original.pdf`, `pages_raw/`, native block text, or physical order. Failed, unavailable, or low-confidence region OCR preserves the risk record and emits `RASTER_TEXT_RISK`.

System packages required by OCRmyPDF vary by operating system. Run:

```bash
uv run legiverted doctor
```

and consult the official OCRmyPDF installation documentation when `tesseract`, Ghostscript, or `qpdf` is unavailable.

## Reproducibility

Each output includes:

- input SHA-256;
- source basename and privacy-safe path metadata by default;
- Legiverted version;
- Git commit when available;
- Python and platform versions;
- complete resolved configuration;
- component versions, execution status, and Docling page coverage/configuration;
- timestamps;
- page, block, chunk, mapping/diagnostic, OCR, vector visual, picture-classification, note, paragraph assembly, raw/canonical visual, table, and QA counts;
- document/page/chunk quality assessments;
- `artifact_registry.json` with relative paths, media types, schema references, record counts, and hashes.

Use a specific Git revision and create a deployment lockfile with `uv lock` in the target environment. The repository also includes `constraints/tested-core.txt` with the direct versions used for release QA. Docling is pinned separately in `requirements/docling.txt` because its large, platform-sensitive dependency graph is installed as an integration layer. See [docs/REPRODUCIBILITY.md](docs/REPRODUCIBILITY.md).

## Privacy and network behavior

Legiverted has no LLM integration, generative feature, cloud inference path, or API-key configuration. Docling picture classification is local and non-generative. Persistent artifacts omit absolute source/home paths and sanitize invocation arguments by default. The immediate CLI response may contain absolute runtime paths for orchestration. Set `record_absolute_paths: true` only when that machine-local disclosure is intentional.

Potential network activity is limited to:

- dependency installation;
- the first local Docling model download, depending on your installation/cache;
- communication with the configured GROBID URL;
- optional behavior of a custom GROBID configuration.

The included GROBID profile disables metadata consolidation. For offline processing, preinstall dependencies and model artifacts, run a local GROBID container, and block outbound network access.

## Truthful quality states

Structural validity does not certify semantic completeness. The manifest/process result expose document quality, while `qa/quality_assessments.jsonl` adds page and chunk scopes. Every scope distinguishes:

- `structurally_valid`: page, marker, ID, and page-safety invariants hold;
- `extraction_complete`: no known Docling, raster-text, or table-structure gap remains;
- `semantic_order_reliable`: no unresolved reading-order, furniture, or caption-association risk remains;
- `citation_ready`: all preceding conditions are true.

QA issues include stable issue ID, severity, quality dimension, scope, physical page/chunk when applicable, related block/asset/mapping IDs, message/context, structured evidence, and suggested remediation. Important content codes include `READING_ORDER_COLUMN_INTERLEAVING_RISK`, `DOCLING_PAGE_COVERAGE_MISMATCH`, `RASTER_TEXT_RISK`, `FIGURE_DUPLICATE_RISK`, `FIGURE_CAPTION_ASSOCIATION_RISK`, `TABLE_STRUCTURE_MISSING`, `TABLE_CAPTION_ASSOCIATION_RISK`, `SEMANTIC_CHUNK_FURNITURE_CONTAMINATION`, `ABSOLUTE_PATH_DISCLOSURE`, `PICTURE_CLASSIFICATION_UNAVAILABLE`, `PICTURE_CLASSIFICATION_FAILED`, `PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED`, `PICTURE_CLASSIFICATION_LOW_CONFIDENCE`, `PICTURE_CLASSIFICATION_CONFLICT`, and `ENRICHMENT_ARTIFACT_MISSING_FROM_REGISTRY`.

## Known limitations

PDF is a presentation format, not a semantic document format. No deterministic parser can guarantee perfect reading order or exact recovery for every PDF. Important limitations include:

- highly irregular, overlapping, or more-than-two-column layouts can still produce uncertain semantic order, which QA reports explicitly;
- equations and code remain ordinary native/semantic text and can be fragmented into spans; v0.4.0 does not enable Docling formula or code enrichment;
- vector drawings are detected as drawing-heavy regions, but arbitrary graphics are not fully reconstructed and a region is not automatically a canonical scholarly figure;
- detected printed page numbers are heuristic and must be checked when confidence is low;
- local OCR can introduce character errors and cannot certify illegible screenshots;
- figure panels/captions and complex tables may remain ambiguous and carry warnings;
- caption associations, typed note anchors, cross-page continuations, and references remain deterministic heuristics and may require page inspection;
- encrypted PDFs requiring a password are rejected.

Legiverted exposes uncertainty instead of hiding it.

## Schema 3.0 migration

Version 0.3.0 intentionally changes the output schema from 2.0 to 3.0. Consumers must select contracts under `schemas/v3/`, ingest explicit semantic mappings and order diagnostics, accept scoped quality and stable issue metadata, use typed `notes.jsonl`, keep vector visuals distinct from raster/canonical figures, and treat cross-page paragraph assemblies as optional comprehension aids. OCR records now expose preprocessing, content-cache provenance, and optional word boxes; `artifact_registry.json` provides portable discovery and integrity hashes.

Semantic block and chunk IDs can change when reconciliation changes. Source hash, physical page, native evidence block ID, and bounding box remain the stable migration anchors. See [Migration from schema 2.0 to 3.0](docs/OUTPUT_SCHEMA.md#migration-from-schema-20-to-30). Do not mix versions in one index without an adapter.

## Development

```bash
uv sync --group dev
uv run ruff check .
uv run mypy src/legiverted
uv run pytest
uv build
```

Or:

```bash
make check
```

See [CONTRIBUTING.md](CONTRIBUTING.md).

## Project status

Legiverted 0.4.0 is an alpha release using output schema 3.0. Breaking changes may still occur before `1.0.0` and will be called out explicitly. Release regression includes a local suite of seven non-redistributable PDFs; neither inputs nor full outputs are tracked. Open an issue with a minimal public PDF or synthetic reproduction when reporting extraction bugs.

## License

[MIT](LICENSE)
