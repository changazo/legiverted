# Citation Workflow

Legiverted separates discovery from verification. Search the reconciled semantic layer, but verify exact language and page identity against immutable evidence before citing it.

## 1. Check document readiness

Read the process result, `manifest.json`, and `qa/qa_report.json`. Do not treat exit code 0 or balanced page markers as content certification.

```bash
legiverted qa /path/to/document-output --json
```

Require the quality state appropriate to the task:

- `structurally_valid`: file, marker, ID, provenance, and page-safety invariants hold;
- `extraction_complete`: no known missing Docling/raster/table content remains;
- `semantic_order_reliable`: no unresolved order affecting retrieval, furniture, or caption risk remains;
- `citation_ready`: all preceding conditions are true.

Quality is also available at page and chunk scopes. A document-level warning need not invalidate every page, but a quote must not be certified from a page/chunk whose scoped assessment is not citation ready without explicit manual verification.

## 2. Discover candidate passages

Search either:

- `chunks/chunks_page_safe.jsonl` for page-safe retrieval; or
- `corpus/semantic_page_bounded.*` for continuous semantic reading.

`agent_corpus_page_bounded.*` is the semantic primary alias. It is not the native exact corpus.

For each candidate retain:

- physical `page_number` and optional internal/printed labels;
- `semantic_block_ids`;
- native `block_ids` and `block_bboxes`;
- paragraph identifiers, with mappings reached through the semantic blocks;
- OCR-region links and semantic-order sources;
- source character ranges, confidence, and scoped quality.

Citation-safe chunks never cross a physical PDF page.

## 3. Inspect the physical page

Use the read-only page join instead of manually opening every JSONL file:

```bash
legiverted inspect-page /path/to/document-output 7 --json
```

The result combines page metadata/quality, native evidence blocks, semantic blocks, semantic mappings, order diagnostics, paragraph assemblies, chunks, OCR regions, figures, picture classifications, vector visuals, tables, notes, and page-related QA issues. It supports existing schema-2.0 and schema-3.0 outputs and does not modify them.

To isolate page issues only:

```bash
legiverted qa /path/to/document-output --page 7 --json
```

Inspect unresolved mappings as reconciliation diagnostics, then inspect low-confidence transitions, raster-risk regions, vector-visual overlap, omitted furniture, figure/table associations, and issue remediation before trusting semantic order. A persisted enrichment mapping gap is not by itself proof of unsafe reading order; a concrete order diagnostic or confidence failure is.

## 4. Follow provenance back to evidence

Resolve each semantic block through `structured/semantic_blocks.jsonl` and `structured/semantic_mappings.jsonl`. Its evidence block IDs and bounding boxes must resolve to `structured/blocks.jsonl` on the same physical page.

Use:

- `corpus/native_exact_page_bounded.*` or `pages_raw/page_XXXX.txt` for native text-side verification;
- `page_images/page_XXXX.png` for layout, glyph, equation, and punctuation inspection;
- `source/original.pdf` as the final physical source of truth.

Semantic normalization, OCR, table reconstruction, figure text, and paragraph assemblies are derived. They can improve comprehension but cannot replace source verification.

## 5. Distinguish page systems

Legiverted records three page identities:

1. `page_number`: one-based physical position in the PDF;
2. `pdf_page_label`: internal PDF label, when present;
3. `printed_page_label`: token detected at a page edge, with source method, token box, and confidence.

State which system a citation uses. Do not silently substitute a printed journal/book token for the physical PDF page number.

## 6. Handle OCR-derived text

An OCR region records its source crop/render, physical page/bounding box, engine/version, languages, preprocessing, confidence, cache provenance, and optional word boxes. OCR supplements the semantic corpus; it does not alter native evidence.

Before quoting OCR-derived language:

1. inspect the region crop and page render;
2. compare the OCR text and word boxes with the visible characters;
3. disclose manual transcription/verification when native text is absent;
4. retain `RASTER_TEXT_RISK` when the region is unavailable, failed, illegible, or low confidence.

Do not present an unverified OCR string as an exact quotation.

## 7. Handle continuations, notes, figures, and tables

Cross-page paragraph assemblies are comprehension aids. Cite their page-safe source segments separately and follow every segment back to evidence; never cite only an assembled string.

Use `structured/notes.jsonl` for typed notes and their page/anchor/evidence links. An unresolved or weakly anchored note requires page inspection.

For visuals, distinguish raw assets, Docling picture classifications, vector-visual regions, and canonical scholarly figures. Follow canonical records back to every source asset and caption block. A classifier label is semantic metadata, not evidence that the asset is a scholarly figure. Confirm its physical page/bounding box, Docling source element, raw-asset/canonical-figure links, confidence, and warnings in `structured/picture_classifications.jsonl`; unresolved, conflicting, or low-confidence classification requires visual inspection. A confident logo/decorative/signature label may support a furniture decision, but neither classification nor a nearby logo can replace the existing caption and geometry gates.

For tables, use the canonical cell-grid JSON plus rendered crop. Markdown/CSV are convenience projections; HTML preserves spans. Verify values and headers visually before exact citation, especially when structure is OCR-derived or warnings remain.

Picture classification does not rewrite or add body text to the semantic corpus. Formula and code enrichment are disabled in v0.4.0, so equations and code must still be verified through native blocks and the original page like any other exact-content claim.

## 8. Record the verification trail

A defensible citation record should preserve at least:

```json
{
  "source_sha256": "<full source hash>",
  "document_id": "sample-document__abc123",
  "schema_version": "3.0",
  "page_number": 7,
  "pdf_page_label": "7",
  "printed_page_label": "477",
  "chunk_id": "<page-safe chunk ID>",
  "semantic_block_ids": ["<semantic block ID>"],
  "evidence_block_ids": ["P0007-B0014"],
  "evidence_bboxes": [[72.0, 221.4, 518.2, 294.6]],
  "verified_against": ["native_exact", "page_render"],
  "citation_ready_at_verification": true
}
```

The example identifiers are illustrative. Persist only relative artifact paths unless machine-local disclosure was explicitly requested.

## Minimum agent rule

An autonomous consumer should never emit an exact quote based only on semantic text. It must verify the passage against native text and/or the physical rendering, surface relevant page/chunk QA issues, and identify the page system used.
