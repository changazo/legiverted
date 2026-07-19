# Legiverted

**Deterministic, page-grounded processing of research PDFs for humans and AI agents.**

[![CI](https://github.com/changazo/legiverted/actions/workflows/ci.yml/badge.svg)](https://github.com/changazo/legiverted/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Legiverted turns a research PDF into a reproducible directory designed for retrieval, quotation, audit, and downstream agent use. The primary corpus preserves physical PDF page boundaries, stable block identifiers, page labels, detected printed page numbers, source coordinates, raw page text, rendered pages, figures, citation-safe chunks, QA reports, and complete processing provenance.

Legiverted contains **no LLM feature**. It does not require an API key, does not send documents to a model provider, and does not use generative rewriting in the canonical extraction path.

## Why Legiverted exists

Typical PDF-to-text conversion optimizes for readable prose. That is not enough when an AI assistant must:

- quote a paper exactly;
- state which physical PDF page contains a passage;
- distinguish the PDF's internal label from a printed journal page number;
- recover the source block and bounding box;
- inspect the rendered page when extraction is suspicious;
- avoid chunks that silently cross page boundaries;
- reproduce the same processing run later.

Legiverted treats the PDF as evidence. The normalized corpus is useful, but `source/original.pdf` remains the source of truth.

## Core guarantees

- The input PDF is copied unchanged to `source/original.pdf` and hashed with SHA-256.
- Every physical page has explicit `PDF_PAGE_START` and `PDF_PAGE_END` markers.
- Every extracted text block receives a stable ID such as `P0007-B0014`.
- Citation-safe chunks never cross a physical PDF page.
- Raw text, normalized text, coordinates, page renders, and QA results remain separately available.
- Optional OCR creates `source/ocr_enriched.pdf`; it never replaces the original.
- Optional enrichment failures are reported and do not silently alter the canonical corpus.
- The CLI is non-interactive and can emit one JSON object for reliable agent orchestration.

## Quick start

Prerequisites:

- Python 3.11 or newer;
- [uv](https://docs.astral.sh/uv/) for environment and command management;
- Docker only when using the optional local GROBID service;
- OCR system packages only when processing scanned PDFs.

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
  "document_id": "research-paper__9f3f0fa1e2c8",
  "error": null,
  "exit_code": 0,
  "manifest": "/another/location/processed-papers/research-paper__9f3f0fa1e2c8/manifest.json",
  "ok": true,
  "output_dir": "/another/location/processed-papers/research-paper__9f3f0fa1e2c8",
  "page_count": 20,
  "primary_corpus": "/another/location/processed-papers/research-paper__9f3f0fa1e2c8/corpus/agent_corpus_page_bounded.txt",
  "warning_count": 0
}
```

`--json` writes exactly one JSON object to stdout. Human-readable diagnostics and progress messages go to stderr. See [Agent usage](docs/AGENT_USAGE.md) and [AGENTS.md](AGENTS.md).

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
└── paper-name__<sha256-prefix>/
    ├── README.md
    ├── manifest.json
    ├── processing_report.json
    ├── source/
    │   ├── original.pdf
    │   ├── sha256.txt
    │   ├── pdf_metadata.json
    │   └── ocr_enriched.pdf          # only when OCR runs
    ├── corpus/
    │   ├── agent_corpus_page_bounded.txt
    │   ├── agent_corpus_page_bounded.md
    │   └── document_normalized.txt
    ├── pages/
    │   └── page_0001.md
    ├── pages_raw/
    │   └── page_0001.txt
    ├── page_images/
    │   └── page_0001.png
    ├── figures/
    ├── tables/
    ├── structured/
    │   ├── pages.jsonl
    │   ├── blocks.jsonl
    │   ├── embedded_images.jsonl
    │   ├── figures.jsonl
    │   ├── tables.jsonl
    │   ├── references.jsonl
    │   └── footnotes.jsonl
    ├── chunks/
    │   └── chunks_page_safe.jsonl
    ├── extractors/
    │   ├── docling/
    │   └── grobid/
    ├── qa/
    │   ├── qa_report.json
    │   ├── suspicious_pages.jsonl
    │   └── visual_overlays/
    └── logs/
```

The exact schema is documented in [docs/OUTPUT_SCHEMA.md](docs/OUTPUT_SCHEMA.md).
 Machine-readable JSON Schemas for manifests, process results, pages, blocks, and chunks are versioned under [`schemas/`](schemas/). Regenerate them with `make schemas`.

## Page boundaries

The primary corpus uses explicit, parseable delimiters:

```text
<<<PDF_PAGE_START
document_id=wallach-2025__abc123
pdf_page_index=6
pdf_page_number=7
pdf_page_label=7
printed_page_label=82238
printed_page_label_confidence=0.970
extraction_source=native
>>>

[P0007-B0014 bbox=[72.0, 221.4, 518.2, 294.6]]
Text from the page...

<<<PDF_PAGE_END
document_id=wallach-2025__abc123
pdf_page_number=7
printed_page_label=82238
>>>
```

Legiverted distinguishes four concepts:

1. `pdf_page_index`: zero-based position inside the file.
2. `pdf_page_number`: one-based physical page position.
3. `pdf_page_label`: internal PDF page label, when available.
4. `printed_page_label`: conservatively detected header/footer number, with source, bounding box, and confidence.

## Processing profiles

| Profile | PyMuPDF | Page renders | OCR | Docling | GROBID | Intended use |
|---|---:|---:|---:|---:|---:|---|
| `fast` | yes | 150 DPI | no | no | no | Fast local extraction of born-digital PDFs |
| `standard` | yes | 200 DPI | automatic | optional | no | General document processing |
| `academic` | yes | 200 DPI | automatic | optional | optional local service | Research papers and bibliographies |
| `strict-citation` | yes | 240 DPI | automatic | optional | optional local service | Quotation and page-level audit |

“Optional” means the profile attempts the component when it is installed or reachable, records its status, and continues with the canonical PyMuPDF layer when it is unavailable. A custom YAML configuration can mark a component as required.

```bash
uv run legiverted process paper.pdf \
  --profile academic \
  --config my-overrides.yaml
```

Example override:

```yaml
ocr:
  languages: [eng, spa]
docling:
  required: true
grobid:
  required: true
  url: http://localhost:8070
```

## Canonical extraction and enrichments

Legiverted keeps extractor responsibilities separate:

- **pypdf**: metadata and internal page labels.
- **PyMuPDF**: physical pages, raw text, ordered text blocks, spans, fonts, bounding boxes, embedded raster images, and page renders.
- **OCRmyPDF**: optional searchable derivative for scanned or low-text PDFs.
- **Docling**: optional structural JSON/Markdown plus provenance-based figure/table crops.
- **GROBID**: optional local TEI, bibliography, and footnote extraction for academic documents.

Docling and GROBID outputs are retained under `extractors/`; they do not overwrite the canonical raw page extraction.

## Citation workflow

For a quotation-capable agent:

1. Search `chunks/chunks_page_safe.jsonl`.
2. Read the matching `page_number`, `block_ids`, and page labels.
3. Retrieve the exact block from `structured/blocks.jsonl` or the bounded page corpus.
4. Verify punctuation and glyphs against `pages_raw/page_XXXX.txt`.
5. When precision matters, inspect `page_images/page_XXXX.png` or `source/original.pdf`.
6. Cite the appropriate printed or physical page number explicitly.

The page-safe chunk file is a retrieval index, not a replacement for source verification.

## CLI reference

```text
legiverted process INPUT_PDF [OPTIONS]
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

OCR is selected page-document-wide using conservative native-text diagnostics. When triggered, OCRmyPDF produces a derivative and PyMuPDF extracts from that derivative. The original remains unchanged.

System packages required by OCRmyPDF vary by operating system. Run:

```bash
uv run legiverted doctor
```

and consult the official OCRmyPDF installation documentation when `tesseract`, Ghostscript, or `qpdf` is unavailable.

## Reproducibility

Each output includes:

- input SHA-256;
- source path at processing time;
- Legiverted version;
- Git commit when available;
- Python and platform versions;
- complete resolved configuration;
- component versions and execution status;
- timestamps;
- page, block, chunk, figure, and QA counts.

Use a specific Git revision and create a deployment lockfile with `uv lock` in the target environment. The repository also includes `constraints/tested-core.txt` with the direct versions used for release QA. Docling is pinned separately in `requirements/docling.txt` because its large, platform-sensitive dependency graph is installed as an integration layer. See [docs/REPRODUCIBILITY.md](docs/REPRODUCIBILITY.md).

## Privacy and network behavior

Legiverted has no LLM integration and no API-key configuration.

Potential network activity is limited to:

- dependency installation;
- the first local Docling model download, depending on your installation/cache;
- communication with the configured GROBID URL;
- optional behavior of a custom GROBID configuration.

The included GROBID profile disables metadata consolidation. For offline processing, preinstall dependencies and model artifacts, run a local GROBID container, and block outbound network access.

## Known limitations

PDF is a presentation format, not a semantic document format. No deterministic parser can guarantee perfect reading order or exact recovery for every PDF. Important limitations include:

- multi-column or irregular layouts may produce imperfect block order;
- equations can be fragmented into spans;
- vector-only figures are not PyMuPDF embedded images, although Docling provenance crops may recover them;
- detected printed page numbers are heuristic and must be checked when confidence is low;
- OCR can introduce character errors;
- captions, footnotes, and references may require GROBID or Docling for strong structure;
- encrypted PDFs requiring a password are rejected.

Legiverted exposes uncertainty instead of hiding it.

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

Legiverted is an alpha release. Its output schema is versioned, but breaking changes may occur before `1.0.0`. Open an issue with a minimal public PDF or a synthetic reproduction when reporting extraction bugs.

## License

[MIT](LICENSE)
