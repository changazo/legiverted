# Agent Usage

Legiverted is intentionally easy to call from an AI coding assistant, shell agent, scheduler, or subprocess wrapper.

## Invocation from another working directory

Assume:

- repository: `/opt/tools/legiverted`
- input: `/workspace/inbox/paper.pdf`
- output root: `/workspace/processed`

```bash
uv --project /opt/tools/legiverted run legiverted process \
  /workspace/inbox/paper.pdf \
  --output-root /workspace/processed \
  --profile strict-citation \
  --json
```

The use of `uv --project` prevents the agent from having to `cd` into the repository.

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
    if completed.returncode != 0 or not payload.get("ok"):
        raise RuntimeError(payload.get("error") or completed.stderr)
    return payload
```

## Suggested agent decision tree

1. Is the file a password-protected PDF? Stop and report that Legiverted does not accept passwords.
2. Is speed more important than enrichment? Use `fast`.
3. Is the task about a research paper? Use `academic`.
4. Is exact quotation or page citation central? Use `strict-citation`.
5. Is GROBID unavailable? Add `--no-grobid` or start the local Compose service.
6. Is OCR unavailable? The pipeline can still process born-digital PDFs; inspect warnings for scans.

## JSON stability

The process command emits a single object with a stable top-level contract. New fields may be added, but existing fields are not intended to change within a schema version.

## Safe quotation

An agent should never treat a normalized chunk as infallible. Use the chunk for discovery, then verify against the matching page. A good citation response states both the page system and the source used for verification.

## Repository wrappers

Use the wrapper matching the host environment when a compact invocation is preferable:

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

The Python wrapper is useful for agents that can call Python but should not depend on shell syntax:

```bash
python /opt/tools/legiverted/scripts/process_pdf.py \
  /workspace/inbox/paper.pdf \
  /workspace/processed \
  --repo /opt/tools/legiverted \
  --profile strict-citation
```

Each wrapper emits the same JSON result contract and exits with the CLI status.
