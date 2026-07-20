from __future__ import annotations

import shutil
from pathlib import Path

from legiverted.exceptions import InputError
from legiverted.models import RuntimePaths


def validate_pdf(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    if not resolved.exists():
        raise InputError(f"Input PDF does not exist: {resolved}")
    if not resolved.is_file():
        raise InputError(f"Input path is not a file: {resolved}")
    if resolved.suffix.lower() != ".pdf":
        raise InputError(f"Input must have a .pdf extension: {resolved}")
    with resolved.open("rb") as handle:
        if b"%PDF-" not in handle.read(1024):
            raise InputError(f"Input does not appear to be a PDF: {resolved}")
    return resolved


def build_runtime_paths(root: Path) -> RuntimePaths:
    paths = RuntimePaths(
        root=root,
        source=root / "source",
        corpus=root / "corpus",
        pages=root / "pages",
        pages_raw=root / "pages_raw",
        pages_semantic=root / "pages_semantic",
        page_images=root / "page_images",
        figures=root / "figures",
        tables=root / "tables",
        structured=root / "structured",
        chunks=root / "chunks",
        extractors=root / "extractors",
        qa=root / "qa",
        visual_overlays=root / "qa" / "visual_overlays",
        ocr_regions=root / "ocr_regions",
        canonical_figures=root / "figures" / "canonical",
        canonical_tables=root / "tables" / "canonical",
        logs=root / "logs",
    )
    for path in paths.model_dump().values():
        Path(path).mkdir(parents=True, exist_ok=True)
    return paths


def prepare_output_dir(root: Path, *, overwrite: bool) -> RuntimePaths:
    if root.exists() and any(root.iterdir()):
        if not overwrite:
            raise InputError(
                f"Output directory already exists and is not empty: {root}. "
                "Pass --overwrite to replace it."
            )
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)
    return build_runtime_paths(root)


def copy_source_pdf(input_pdf: Path, source_dir: Path) -> Path:
    target = source_dir / "original.pdf"
    shutil.copy2(input_pdf, target)
    return target
