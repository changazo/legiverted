# Contributing

Contributions are welcome, especially synthetic PDF fixtures, parser QA checks, and fixes that improve traceability without silently rewriting source text.

## Setup

```bash
uv sync --group dev
uv run pytest
uv run ruff check .
uv run mypy src/legiverted
```

Full optional stack on Linux or macOS:

```bash
./scripts/install_full.sh --dev
docker compose up -d grobid
```

Full optional stack on Windows PowerShell:

```powershell
./scripts/install_full.ps1 -Dev
docker compose up -d grobid
```

## Pull requests

- Add or update tests.
- Keep the core pipeline usable without Docling, OCRmyPDF, or GROBID.
- Do not add an LLM or hosted generative API dependency.
- Do not mutate the source PDF.
- Preserve backward compatibility within the current output schema version when practical.
- Document uncertainty instead of hiding it behind aggressive normalization.

## Test PDFs

Do not commit copyrighted papers unless redistribution is clearly permitted. Prefer programmatically generated fixtures or small public-domain samples.
