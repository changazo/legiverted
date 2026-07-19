# Changelog

All notable changes to Legiverted will be documented in this file.

The project follows [Semantic Versioning](https://semver.org/) after the first stable release. While the project is pre-1.0, output-schema changes may still be breaking and will be called out explicitly.

## [0.1.0] - 2026-07-19

### Added

- Deterministic CLI for processing PDFs from arbitrary filesystem locations.
- Page-bounded text corpus with explicit physical-page delimiters.
- Stable page, block, and page-safe chunk identifiers.
- Raw and normalized per-page text, bounding boxes, page labels, printed-page-label detection, page renders, embedded images, and QA overlays.
- SHA-256 source preservation and detailed processing manifests.
- `fast`, `standard`, `academic`, and `strict-citation` profiles.
- Optional local OCRmyPDF, Docling, and GROBID integrations.
- Machine-readable JSON stdout contract and stable exit codes for coding agents.
- Linux/macOS shell, Windows PowerShell, and Python wrapper scripts.
- CI, tests, type checking, linting, Docker support, contribution guidance, and agent instructions.

[0.1.0]: https://github.com/changazo/legiverted/releases/tag/v0.1.0
