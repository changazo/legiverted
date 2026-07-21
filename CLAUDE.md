# Claude Code Instructions

Read and follow [AGENTS.md](AGENTS.md). In particular:

- invoke the non-interactive CLI with explicit paths and `--json`; PDFs may live outside this repository;
- keep Legiverted local and deterministic: never add an LLM, VLM, hosted/generative API, cloud OCR/inference, or API-key path; the only v0.4.0 enrichment is local, non-generative Docling picture classification, while the restricted Docling pipeline omits formula/code, picture-description, and generative chart stages entirely;
- preserve the schema-3 three-layer boundary between immutable native evidence, reconciled semantics, and retrieval outputs;
- never modify or replace the original PDF, native/raw text, physical page boundaries/order, hashes, spans, or bounding boxes;
- search semantic page-safe chunks, but verify quotations in the native exact corpus, page render, or original PDF;
- inspect Docling requested/seen and reliable/unreliable pages, picture-classification stage/model/cache provenance and unresolved links, semantic mappings, order diagnostics, OCR risks, and document/page/chunk quality;
- remember that `ok` mirrors document `citation_ready`; exit code 0 can still describe degraded, non-certified artifacts;
- keep `LIKELY_PAGE_FURNITURE` as raw vector evidence, verify every asset in a `spatial_multipanel_group`, and treat `TABLE_CAPTION_ASSOCIATION_RISK` as citation-blocking rather than as missing cell structure;
- keep repeated furniture in evidence while excluding it from semantic chunks by default;
- keep local region OCR separate from native text and preserve attempts, selection/outcome, residual risk, preprocessing, cache, confidence, and word-box provenance;
- distinguish embedded/raw assets, local picture-classification metadata, vector-visual regions, canonical scholarly figures, and structured tables; never promote a figure from its classification alone;
- treat cross-page paragraph assemblies as comprehension aids and cite their page-safe evidence segments;
- use typed `structured/notes.jsonl`; treat `footnotes.jsonl` as a compatibility subset;
- use `artifact_registry.json` for portable discovery/integrity and `inspect-page`/`qa` for read-only diagnostics;
- leave absolute-path persistence disabled unless explicitly requested;
- do not use `--overwrite` without a clear, authorized reason;
- never commit any of the seven local non-redistributable regression PDFs or their full generated outputs.
