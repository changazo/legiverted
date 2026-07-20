# Agent Usage

Legiverted is designed for an AI coding assistant, shell agent, scheduler, or subprocess wrapper. Processing is local, deterministic, non-interactive, and contains no LLM, generative API, hosted inference service, or API-key configuration.

## Invocation from another working directory

Assume:

- repository: `/opt/tools/legiverted`;
- input: `/workspace/inbox/paper.pdf`;
- output root: `/workspace/processed`.

```bash
uv --project /opt/tools/legiverted run legiverted process \
  /workspace/inbox/paper.pdf \
  --output-root /workspace/processed \
  --profile strict-citation \
  --json
```

`uv --project` avoids changing the working directory. Absolute and relative PDF paths are supported, including files outside the repository.

## Minimal subprocess example

```python
from __future__ import annotations

import json
import subprocess
from pathlib import Path


def process_pdf(repo: Path, pdf: Path, output_root: Path) -> dict[str, object]:
    command = [
        "uv",
        "--project",
        str(repo.resolve()),
        "run",
        "legiverted",
        "process",
        str(pdf.resolve()),
        "--output-root",
        str(output_root.resolve()),
        "--profile",
        "strict-citation",
        "--json",
    ]
    completed = subprocess.run(command, check=False, capture_output=True, text=True)
    payload = json.loads(completed.stdout)
    if completed.returncode != 0:
        raise RuntimeError(payload.get("error") or completed.stderr)
    if not payload.get("ok") or not payload.get("citation_ready"):
        raise RuntimeError(
            "Artifacts were generated, but QA did not certify citation readiness; "
            f"inspect {payload.get('manifest')} and qa/qa_report.json"
        )
    return payload
```

Do not equate process completion with content quality. A caller that only needs best-effort retrieval may accept `citation_ready: false`, but it should surface the affected QA issue codes and pages.

## Suggested agent decision tree

1. If the file is password-protected, stop: Legiverted does not accept passwords.
2. Run `legiverted doctor --json` when local dependencies are unknown.
3. Use `fast` when speed is more important than semantic enrichment.
4. Use `academic` for research papers and optional local GROBID extraction.
5. Use `strict-citation` when quotations, mixed raster/native pages, or page audit matter.
6. If GROBID is unavailable, add `--no-grobid` or start the local Compose service.
7. If Docling is optional and incomplete, retain the geometric fallback and report `DOCLING_PAGE_COVERAGE_MISMATCH`.
8. If Docling is required and incomplete, honor the nonzero exit.
9. If raster OCR is unavailable or uncertain, report each `RASTER_TEXT_RISK` page rather than claiming completeness.

## Machine-readable result

`--json` emits exactly one object on stdout; diagnostics go to stderr. Read:

- runtime paths: `output_dir`, `manifest`, `primary_corpus`;
- contract selector: `schema_version` (currently `2.0`);
- counts: `page_count`, `warning_count`;
- quality: `structurally_valid`, `extraction_complete`, `semantic_order_reliable`, `citation_ready`;
- readiness alias and command outcome: `ok` mirrors `citation_ready`; `error` and `exit_code` describe command failure/completion.

The schema-2.0 quality fields are independent. For example, balanced page markers can produce `structurally_valid: true` while missing raster text produces `extraction_complete: false` and `citation_ready: false`.

## Choosing the right corpus

Use the semantic layer for discovery:

1. search `chunks/chunks_page_safe.jsonl` or `corpus/semantic_page_bounded.*`;
2. read the chunk's physical page, semantic IDs, native evidence IDs, bounding boxes, source modes, confidence, and OCR-region links;
3. resolve the record in `structured/semantic_blocks.jsonl` and `structured/blocks.jsonl`;
4. verify exact text in `corpus/native_exact_page_bounded.*` or `pages_raw/`;
5. inspect `page_images/page_XXXX.png` or `source/original.pdf` for punctuation, glyphs, equations, and layout;
6. state whether the citation uses a physical PDF page, internal PDF label, or printed page token.

Semantic and OCR-derived text must not be presented as an exact quote until it is verified against physical evidence.

## Coverage and quality inspection

Inspect these records before declaring a document complete:

- `extractors/docling/coverage.json`: requested pages, represented pages, missing pages, version and configuration;
- `structured/ocr_regions.jsonl`: region risk, OCR engine and confidence;
- `structured/canonical_figures.jsonl`: grouped assets, captions and warnings;
- `structured/canonical_tables.jsonl`: structured-table bundle paths and warnings;
- `qa/qa_report.json`: issue severity, page, related IDs, evidence and remediation;
- `manifest.json.quality`: the final four-state summary.

`visual_asset_count` is not the number of scholarly figures. Use `canonical_figure_count` for that purpose.

## Repository wrappers

```bash
/opt/tools/legiverted/scripts/process_pdf.sh \
  /workspace/inbox/paper.pdf \
  /workspace/processed \
  strict-citation
```

```powershell
C:\tools\legiverted\scripts\process_pdf.ps1 `
  C:\workspace\inbox\paper.pdf `
  C:\workspace\processed `
  strict-citation
```

```bash
python /opt/tools/legiverted/scripts/process_pdf.py \
  /workspace/inbox/paper.pdf \
  /workspace/processed \
  --repo /opt/tools/legiverted \
  --profile strict-citation
```

Each wrapper emits the same JSON result contract and preserves the CLI exit status.

## Persistence and privacy

Schema 2.0 persists source basenames, hashes, stable document IDs, processing-root-relative paths, and sanitized command arguments by default. The immediate JSON response may expose absolute runtime paths so the caller can open the output. Set `record_absolute_paths: true` only when the user intentionally wants machine-local paths stored.

Do not commit copyrighted PDFs or their generated output trees. Use synthetic, generated, or redistributable fixtures for automated regression tests.
