# Reproducibility

Legiverted's default pipeline is local, deterministic, non-interactive, and scriptable. It does not use an LLM, VLM, generative AI API, hosted inference service, API key, cloud OCR, or cloud document-processing dependency. Its optional Docling picture classifier is local and non-generative.

## What to preserve

A reproducible run requires more than repository source. Preserve:

- exact input PDF bytes and SHA-256;
- Legiverted package version and Git revision;
- output `schema_version`;
- deployment lockfile from the selected revision;
- selected profile and override YAML;
- complete resolved configuration from the manifest;
- Python, platform, PyMuPDF, pypdf, Docling, OCR, and GROBID versions;
- Docling's requested range, batches, item provenance, reliable/unreliable pages, resolved picture-classification settings, classifier repository/revision, configuration, cache key/hit, and local classifier artifacts;
- GROBID image tag or digest;
- OCR language packs, executable versions, preprocessing, attempted/selected PSMs, selection evidence, OCR algorithm revision, and cache key;
- operating system, CPU architecture, and relevant rendering/font environment.

`manifest.json`, `processing_report.json`, `artifact_registry.json`, `extractors/docling/coverage.json`, `qa/qa_report.json`, and `legiverted doctor --json` jointly expose the run state. Platform-specific system packages are not normalized into one portable lockfile.

## Two reproducibility levels

The invariant evidence layer contains:

- `source/original.pdf` and its SHA-256;
- physical page order and labels;
- native page text and native blocks;
- spans, geometry, fonts, and physical order;
- page renders and source-linked assets.

The reconciled semantic and retrieval layers are deterministic for fixed source bytes, code revision, dependency/classifier versions, platform, and configuration. They include semantic mappings, order diagnostics, block roles, OCR regions, vector visuals, picture classifications, canonical figures/tables, typed notes, cross-page assemblies, semantic corpora, chunks, and scoped QA.

Rendering, OCR, and local classifier output can vary across operating systems, font backends, dependency versions, CPU instructions, or classifier artifact revisions. Reproducibility therefore has two levels:

1. **Evidence reproducibility:** identical source hash, physical pages, native records, and provenance.
2. **Semantic reproducibility:** identical locked environment, local artifacts, configuration, reconciliation records, quality issues, and retrieval output.

Never substitute normalized, OCR-derived, reordered, or assembled text when comparing native evidence.

## Content-addressed caches

Docling and region OCR use local content-addressed caches when enabled. Cache hits are valid only when the source content and every output-affecting setting match.

The Docling key includes source identity, Docling version, requested page range/batching, `classify_pictures`, `picture_images_scale`, the immutable classifier snapshot revision, resolved model settings, and the complete conversion configuration. Changing classification enablement, image scale, model revision, or any other output-affecting option invalidates reuse. Coverage records retain the key/hit, stage audit, and reliable/unreliable page lists; a cached return is still subject to the same full-range and classification-provenance checks. Complete Docling outputs are cached only after successful, complete processing.

The OCR key includes the source crop/image bytes, engine/version, languages, configured and retry PSMs, preprocessing configuration, and OCR algorithm revision. OCR records persist the content key and hit status, not a machine-local cache path. Disabling word boxes changes the persisted representation; changing preprocessing or recognition settings prevents reuse of an incompatible result.

Caches improve repeated-run speed but are not evidence and should not be the only archived copy of a result. Removing a cache does not invalidate existing output artifacts.

## Artifact integrity

`artifact_registry.json` lists generated artifacts by relative path with media type, applicable schema, record count, and SHA-256. Use it to discover portable outputs and verify bytes after transfer or archival. The registry does not hash itself, avoiding a recursive self-reference.

The source hash remains the stable document identity anchor. Semantic IDs can legitimately change when reconciliation logic changes; compare them through physical page, native block ID, and bounding box rather than position alone.

## Strong reproducibility procedure

1. Pin a Git commit and Legiverted version.
2. Generate and archive `uv.lock`, then install with `uv sync --frozen`.
3. Preload and identify Docling layout/table and picture-classifier artifacts before offline execution.
4. Pin the local GROBID image by digest and keep metadata consolidation disabled unless intentionally enabled.
5. Record Tesseract/OCRmyPDF versions and installed language packs.
6. Run in a controlled container or reproducible host image when byte-level derived-output comparison matters.
7. Archive the original PDF/hash, selected profile, override YAML, manifest, processing report, Docling coverage, picture classifications, QA report, artifact registry, schemas, and full output directory.
8. Validate registry hashes and all schema-bound artifacts.
9. Compare mappings, diagnostics, scoped quality, and issue codes—not only file counts.
10. Inspect representative pages with the read-only CLI:

```bash
legiverted inspect-page /path/to/document-output 1 --json
legiverted qa /path/to/document-output --json
```

## Recommended release validation

For a release candidate, run the repository's full unit/integration suite, Ruff, strict mypy, Python compilation, JSON Schema and YAML validation, package build, wheel installation in a clean environment, and CLI smoke tests from outside the repository with both relative and absolute PDF paths.

Manual regression currently uses a local suite of seven non-redistributable PDFs covering scholarly layouts, mixed native/raster pages, columns, composite footers, figures, vector visuals, tables, and notes. The PDFs and full generated outputs must remain untracked. Commit only compact observations plus synthetic, generated, or explicitly redistributable fixtures.

## Network boundary

Document content requires no hosted service. Potential network activity is limited to dependency/container installation, initial acquisition of local Docling layout/table/classifier artifacts, or a user-configured nonlocal GROBID URL. The bundled GROBID setup is local and disables bibliographic consolidation by default. Docling remote services and external plugins are disabled. Legiverted uses a restricted pipeline that does not construct formula/code, picture-description, or generative chart stages; formula/code flags remain forced `false` and are not configurable in v0.4.0.

For strict offline operation:

1. preinstall dependencies, OCR language packs, container images, and Docling model artifacts;
2. use the bundled local GROBID service or disable GROBID explicitly;
3. run `legiverted doctor --json` before isolation;
4. block outbound network access during processing.

## Path privacy

Persistent artifacts record source basename/hash, stable document ID, relative output paths, content cache keys, and sanitized invocation arguments by default. They do not record absolute source/home or cache paths.

The immediate CLI result may include absolute runtime output paths because an orchestrator needs to locate files. Set `record_absolute_paths: true` only for a deliberate machine-local audit. With the default `false`, `ABSOLUTE_PATH_DISCLOSURE` reports a persisted source/home-path leak.
