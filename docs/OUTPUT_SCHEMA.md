# Output Schema

## Versioned JSON Schemas

The repository ships Draft 2020-12 JSON Schemas under `schemas/` for the process result, manifest, page record, text block, and citation-safe chunk. Run `make schemas` after intentional Pydantic model changes and commit the regenerated files.


Legiverted outputs are directory-based and self-describing. `manifest.json` contains `schema_version`.

## `structured/pages.jsonl`

One JSON object per physical PDF page.

Important fields:

- `page_index`: zero-based physical index.
- `page_number`: one-based physical page number.
- `pdf_page_label`: internal PDF label.
- `printed_page_label`: detected header/footer number with source, confidence, and bounding box.
- `width`, `height`, `rotation`: page geometry.
- `extraction_source`: `native` or `ocr_enriched`.
- `raw_text`: direct sorted page extraction.
- `normalized_text`: conservative Unicode/whitespace normalization.
- `blocks`: ordered text blocks with lines and spans.
- `page_image_path`: relative render path.

## `structured/blocks.jsonl`

One JSON object per text block. IDs follow `P####-B####` and are stable within a given extractor/configuration version.

Each block includes:

- page number;
- block index;
- bounding box;
- block text;
- lines;
- spans, fonts, sizes, flags, and colors.

## `chunks/chunks_page_safe.jsonl`

Every chunk belongs to exactly one physical page. The validator rejects foreign-page block IDs.

Each chunk includes:

- `chunk_id`;
- `document_id`;
- physical and printed page labels;
- source block IDs;
- source character ranges;
- text and character count.

## Page-bounded corpus

`corpus/agent_corpus_page_bounded.txt` is a line-oriented representation with explicit start/end markers. Marker keys are stable and easy to parse without Markdown rendering.

## Figures and tables

`structured/embedded_images.jsonl` describes raster images extracted directly from PDF image XObjects.

`structured/figures.jsonl` combines:

- PyMuPDF embedded raster images;
- Docling provenance crops, when available.

`structured/tables.jsonl` contains Docling provenance crops when available. GROBID TEI remains in `extractors/grobid/fulltext.tei.xml`.

## Empty files

When an optional extractor does not run, Legiverted still creates empty JSONL files for references and footnotes. Downstream systems can depend on file presence without treating absence as execution success.
