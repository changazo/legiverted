# Architecture

## Design principles

1. Preserve the source.
2. Ground text in physical pages and coordinates.
3. Separate raw extraction from normalization and enrichment.
4. Keep optional components replaceable.
5. Make uncertainty and component failure visible.
6. Prefer deterministic local processing over opaque generation.
7. Make the CLI safe for unattended agent execution.

## Pipeline

```text
input PDF
  -> validation + SHA-256
  -> pypdf metadata/page labels
  -> native-text diagnostics
  -> optional OCRmyPDF derivative
  -> PyMuPDF pages, blocks, spans, coordinates, images, renders
  -> conservative normalization
  -> explicit page-bounded corpus
  -> page-safe chunks
  -> optional Docling structural export and crops
  -> optional local GROBID TEI/references/footnotes
  -> QA invariants and overlays
  -> manifest and processing report
```

## Canonical versus derived data

Canonical evidence:

- `source/original.pdf`
- its SHA-256
- physical page ordering
- page renders
- raw page extraction and geometry

Derived data:

- normalized text;
- inferred printed page labels;
- chunks;
- inferred captions;
- Docling structure;
- GROBID TEI.

Derived data is never allowed to overwrite the evidence layer.
