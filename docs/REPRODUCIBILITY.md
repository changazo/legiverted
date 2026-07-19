# Reproducibility

A reproducible Legiverted run requires more than the repository source.

Record and preserve:

- the exact input PDF bytes;
- input SHA-256;
- Legiverted Git revision;
- a deployment-specific `uv.lock` generated from the chosen Git revision;
- selected profile and override YAML;
- optional model artifacts used by Docling;
- GROBID image tag or digest;
- OCR language packs and system executable versions;
- operating system and CPU architecture.

Legiverted writes most of this information to `manifest.json`. External system package versions are exposed by `legiverted doctor` but are not all automatically normalized across operating systems.

## Byte-for-byte versus semantic reproducibility

Page renders and model-based structure may differ across platforms, library versions, or font/render backends. The primary goal is evidence-preserving semantic reproducibility: the same source hash, physical pages, traceable blocks, and explicit configuration.

For the strongest reproducibility:

1. use a specific Git commit;
2. generate and archive `uv.lock`, then use `uv sync --frozen`;
3. pin the GROBID Docker image by digest;
4. cache/freeze Docling artifacts;
5. process inside a controlled container image;
6. archive the complete output directory.
