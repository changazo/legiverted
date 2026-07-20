# Reproducibility

Legiverted's complete default pipeline is local, deterministic, and scriptable. It does not use an LLM, generative AI API, hosted inference service, API key, or cloud document-processing dependency.

A reproducible run requires more than repository source. Record and preserve:

- exact input PDF bytes and SHA-256;
- Legiverted package version and Git revision;
- output `schema_version`;
- a deployment-specific `uv.lock` from the chosen revision;
- selected profile and override YAML;
- PyMuPDF, pypdf, Docling, OCR and GROBID versions;
- Docling's requested page range, page provenance, configuration, and local model artifacts;
- GROBID image tag or digest;
- OCR language packs and local executable versions;
- operating system and CPU architecture.

`manifest.json`, `processing_report.json`, `extractors/docling/coverage.json`, and `legiverted doctor --json` collectively expose this information. Platform-specific system package descriptions are not normalized across operating systems.

## Evidence and derived-output reproducibility

The invariant evidence layer is:

- `source/original.pdf` and its hash;
- physical page ordering and labels;
- raw native page text;
- native blocks, spans, geometry, and physical order;
- source-linked page renders and visual assets.

The reconciled semantic and retrieval layers are deterministic for fixed source bytes, Legiverted revision, dependency/model versions, platform, and configuration. They include Docling mappings, geometric reading order, block roles, OCR regions, canonical figures/tables, semantic corpora, and chunks.

Page rendering, OCR, and Docling model output can differ across platforms, dependency versions, font backends, CPU instructions, or model artifact revisions. Reproducibility therefore means both:

1. evidence reproducibility: identical source hash, physical pages, native records, and provenance;
2. semantic reproducibility: identical locked environment, local artifacts, configuration, semantic records, quality issues, and retrieval outputs.

Do not substitute a normalized, OCR-derived, or semantically reordered corpus when comparing the native evidence layer.

## Strong reproducibility procedure

1. Pin a Git commit and Legiverted version.
2. Generate and archive `uv.lock`, then install with `uv sync --frozen`.
3. Cache and identify Docling model artifacts before offline execution.
4. Pin the local GROBID image by digest and keep metadata consolidation disabled unless explicitly needed.
5. Record Tesseract/OCRmyPDF language packs and versions.
6. Run in a controlled container or reproducible host image.
7. Archive the selected profile, override YAML, original PDF, hash, manifest, processing report, Docling coverage, QA report, schemas, and full output directory.
8. Compare quality states and issue codes, not only file counts.

## Network boundary

Document processing itself requires no hosted service. Potential network activity is limited to dependency/image installation, the initial acquisition of local Docling model artifacts, or a user-configured nonlocal GROBID URL. The bundled GROBID setup is local and disables bibliographic consolidation by default. For strict offline operation, preinstall dependencies and artifacts, use the local container, and block outbound network access.

## Path privacy

By default, persisted artifacts record the source basename and hash, stable document ID, relative output paths, and sanitized invocation arguments. They do not record absolute source/home paths. This default makes outputs more portable and avoids leaking workstation details.

The immediate CLI JSON response may contain absolute runtime paths because an orchestrator needs to locate files. Set `record_absolute_paths: true` only for a deliberate machine-local audit. With the default `false`, `ABSOLUTE_PATH_DISCLOSURE` warns if persisted text contains an absolute user/source path.

## Regression fixtures

Copyrighted PDFs and their full outputs may be used locally for manual regression but must not be committed. Automated tests should generate fixtures or use explicitly redistributable documents. Store expected behavior as assertions and compact metadata, not copyrighted full-text snapshots.
