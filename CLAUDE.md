# Claude Code Instructions

Read and follow [AGENTS.md](AGENTS.md). The important operational rules are:

- invoke the CLI with absolute paths and `--json`;
- PDFs may live outside this repository;
- do not add an LLM or hosted API step;
- never modify `source/original.pdf`;
- use page-safe chunks for retrieval and page renders/original PDF for exact quotation verification;
- do not use `--overwrite` without a clear reason.
