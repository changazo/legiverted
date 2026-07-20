# Claude Code Instructions

Read and follow [AGENTS.md](AGENTS.md). In particular:

- invoke the non-interactive CLI with explicit paths and `--json`;
- PDFs may live outside this repository;
- Legiverted must remain local and deterministic: do not add an LLM, hosted API, cloud inference, or API-key path;
- preserve the three-layer boundary between immutable native evidence, reconciled semantics, and retrieval outputs;
- never modify or replace `source/original.pdf`, native/raw text, physical page boundaries, hashes, or bounding boxes;
- search semantic page-safe chunks, but verify quotations in the native exact corpus, page render, or original PDF;
- inspect Docling page coverage and all four quality booleans; schema-2 `ok` mirrors `citation_ready`, while the exit code reports command completion;
- keep repeated furniture in evidence while excluding it from semantic chunks;
- keep region OCR separate from native text and linked to its source region;
- distinguish raw visual assets from canonical scholarly figures and structured tables;
- leave absolute-path persistence disabled unless explicitly requested;
- do not use `--overwrite` without a clear, authorized reason;
- never commit copyrighted manual-regression PDFs or their generated outputs.
