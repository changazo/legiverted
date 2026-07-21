from __future__ import annotations

from pathlib import Path
from typing import Any

from pypdf import PdfReader

from legiverted.exceptions import InputError
from legiverted.models import PDFInspection
from legiverted.utils import sha256_file


def _clean_metadata(metadata: Any) -> dict[str, Any]:
    if metadata is None:
        return {}
    cleaned: dict[str, Any] = {}
    for key, value in dict(metadata).items():
        clean_key = str(key).lstrip("/")
        try:
            cleaned[clean_key] = str(value)
        except Exception:
            cleaned[clean_key] = repr(value)
    return cleaned


def inspect_pdf(path: Path) -> PDFInspection:
    try:
        reader = PdfReader(str(path), strict=False)
    except Exception as exc:  # pypdf raises several format-specific exceptions
        raise InputError(f"Could not open PDF with pypdf: {exc}") from exc

    encrypted = bool(reader.is_encrypted)
    if encrypted:
        try:
            unlocked = bool(reader.decrypt(""))
        except Exception as exc:
            raise InputError(
                "Encrypted PDF requires a password; password input is not supported."
            ) from exc
        if not unlocked:
            raise InputError("Encrypted PDF requires a password; password input is not supported.")

    labels: list[str | None]
    try:
        labels = [str(label) if label is not None else None for label in reader.page_labels]
    except Exception:
        labels = [None] * len(reader.pages)

    if len(labels) != len(reader.pages):
        labels = [str(index + 1) for index in range(len(reader.pages))]

    return PDFInspection(
        source_path=str(path),
        file_name=path.name,
        sha256=sha256_file(path),
        size_bytes=path.stat().st_size,
        page_count=len(reader.pages),
        page_labels=[str(label) if label is not None else None for label in labels],
        metadata=_clean_metadata(reader.metadata),
        encrypted=encrypted,
    )
