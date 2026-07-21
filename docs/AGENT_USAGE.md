# Agent Usage

Legiverted is designed for coding assistants, shell agents, schedulers, and subprocess wrappers. Processing is local, deterministic, non-interactive, and contains no LLM, VLM, generative API, hosted inference service, cloud OCR, or API-key configuration. Docling picture classification is local and non-generative.

## Invocation from another working directory

Assume:

- repository: `/opt/tools/legiverted`;
- input: `/workspace/inbox/input.pdf`;
- output root: `/workspace/processed`.

```bash
uv --project /opt/tools/legiverted run legiverted process \
  /workspace/inbox/input.pdf \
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
    if payload.get("schema_version") != "3.0":
        raise RuntimeError(f"Unsupported output schema: {payload.get('schema_version')}")
    if not payload.get("citation_ready"):
        raise RuntimeError(
            "Artifacts were generated, but QA did not certify citation readiness; "
            f"inspect {payload.get('manifest')} and qa/qa_report.json"
        )
    return payload
```

Do not equate process completion with content quality. A caller that accepts best-effort retrieval may use an exit-0 output with `citation_ready: false`, but it must surface affected QA issue codes/pages and avoid presenting it as certified.

## Suggested decision tree

1. Reject password-protected input; Legiverted does not accept passwords.
2. Run `legiverted doctor --json` when local dependencies are unknown.
3. Use `fast` only when deterministic born-digital extraction is sufficient.
4. Use `academic` for local Docling structure, local picture classification, and optional local GROBID enrichment.
5. Use `strict-citation` for quotations, mixed raster/native pages, and page audit.
6. If GROBID is unavailable, start the local Compose service or add `--no-grobid` when permitted.
7. Never disable Docling/OCR merely to make a warning disappear.
8. Honor nonzero exit codes when a required component or mandatory QA invariant fails.
9. Treat exit code 0 plus `ok: false` as usable-but-degraded output, not success certification.
10. Inspect document and affected page/chunk quality before using retrieval results.

## Machine-readable process result

`process --json` emits exactly one JSON object on stdout; diagnostics go to stderr. Consume at least:

- runtime paths: `output_dir`, `manifest`, `primary_corpus`;
- contract selector: `schema_version` (new runs use `3.0`);
- counts: `page_count`, `warning_count`;
- quality: `structurally_valid`, `extraction_complete`, `semantic_order_reliable`, `citation_ready`;
- readiness/command state: `ok`, `error`, and `exit_code`.

`ok` mirrors document-level `citation_ready`. The four quality fields remain independent: balanced markers can coexist with missing raster text or uncertain order.

## Read-only diagnostics

Inspect one physical page without reprocessing:

```bash
uv --project /opt/tools/legiverted run legiverted inspect-page \
  /workspace/processed/input__abc123def456 7 --json
```

The payload joins page metadata and scoped quality with evidence/semantic blocks, mappings, order diagnostics, paragraph assemblies, chunks, OCR regions, figures, picture classifications, vector visuals, tables, notes, and QA issues.

Read all QA or filter one page:

```bash
uv --project /opt/tools/legiverted run legiverted qa \
  /workspace/processed/input__abc123def456 --json

uv --project /opt/tools/legiverted run legiverted qa \
  /workspace/processed/input__abc123def456 --page 7 --json
```

Both commands read schema-2.0 and schema-3.0 output directories. They do not modify artifacts.

## Choosing the right corpus

Use the semantic layer for discovery:

1. search `chunks/chunks_page_safe.jsonl` or `corpus/semantic_page_bounded.*`;
2. read physical page, semantic/evidence IDs and boxes, paragraph IDs, source modes, OCR links, confidence, and chunk quality;
3. resolve semantic records and mappings in `structured/semantic_blocks.jsonl` and `structured/semantic_mappings.jsonl`;
4. resolve native evidence in `structured/blocks.jsonl`;
5. verify exact text in `corpus/native_exact_page_bounded.*` or `pages_raw/`;
6. inspect `page_images/page_XXXX.png` or `source/original.pdf` for punctuation, glyphs, equations, and layout;
7. state whether the citation uses a physical page, internal PDF label, or printed token.

Semantic, OCR-derived, table-reconstructed, and cross-page assembled text must not be presented as an exact quote until verified against physical evidence. Citation-safe chunks never cross pages; paragraph assemblies are comprehension aids only.

## Coverage and provenance inspection

Before declaring a document complete, inspect:

- `artifact_registry.json`: relative artifact inventory, record counts, and hashes;
- `extractors/docling/coverage.json`: requested/seen/missing and reliable/unreliable pages, batches, configuration, and cache provenance;
- `structured/semantic_mappings.jsonl`: resolved grouping and unmatched native/Docling elements;
- `structured/order_diagnostics.jsonl`: region/column transitions and confidence;
- `structured/ocr_regions.jsonl`: raster risk, preprocessing, local engine confidence, word boxes, and cache provenance;
- `structured/vector_visuals.jsonl`: drawing-heavy regions and semantic-overlap risk;
- `structured/picture_classifications.jsonl`: local labels/scores, classifier and Docling provenance, raw/canonical visual links, confidence, warnings, and unresolved state;
- `structured/canonical_figures.jsonl` and `canonical_tables.jsonl`: grouped provenance, captions, structure, and warnings;
- `structured/notes.jsonl`: typed/anchored or unresolved notes;
- `structured/paragraph_assemblies.jsonl`: optional cross-page continuation segments;
- `qa/quality_assessments.jsonl`: document/page/chunk readiness;
- `qa/qa_report.json`: stable issue IDs, dimensions, scopes, evidence, and remediation.

`visual_asset_count` is not the number of scholarly figures. Use `canonical_figure_count` for that purpose. A picture label is only a semantic signal and cannot establish scholarly-figure status by itself; inspect the raw asset, geometry, caption, and canonicalization warnings. Surface `PICTURE_CLASSIFICATION_UNAVAILABLE`, `PICTURE_CLASSIFICATION_FAILED`, `PICTURE_CLASSIFICATION_PROVENANCE_UNRESOLVED`, `PICTURE_CLASSIFICATION_LOW_CONFIDENCE`, `PICTURE_CLASSIFICATION_CONFLICT`, and `ENRICHMENT_ARTIFACT_MISSING_FROM_REGISTRY` at their recorded scopes. A page being present in Docling output does not make it reliable; consult the reliable page list.

The `academic` and `strict-citation` profiles enable classification; `fast` and `standard` do not. Custom YAML exposes only `docling.classify_pictures` and `docling.picture_images_scale` for this feature. Inspect the processing report's configured/requested/effective state before trusting it. Formula/code enrichments are VLM-backed in the supported Docling version, so their flags stay false, their stages are omitted from the restricted pipeline, and they have no supported configuration keys or canonical layers.

## Repository wrappers

```bash
/opt/tools/legiverted/scripts/process_pdf.sh \
  /workspace/inbox/input.pdf \
  /workspace/processed \
  strict-citation
```

```powershell
C:\tools\legiverted\scripts\process_pdf.ps1 `
  C:\workspace\inbox\input.pdf `
  C:\workspace\processed `
  strict-citation
```

```bash
python /opt/tools/legiverted/scripts/process_pdf.py \
  /workspace/inbox/input.pdf \
  /workspace/processed \
  --repo /opt/tools/legiverted \
  --profile strict-citation
```

Each wrapper emits the process JSON contract and preserves the CLI exit status.

## Persistence, privacy, and local regression

Schema 3.0 persists source basename/hash, stable document ID, processing-root-relative paths, content cache keys, and sanitized invocation arguments by default. The immediate JSON response may expose runtime paths. Set `record_absolute_paths: true` only when machine-local persistence is intentional.

Do not commit copyrighted PDFs or their generated trees. The manual regression suite consists of seven local, non-redistributable PDFs; automated tests use synthetic, generated, or explicitly redistributable fixtures.
