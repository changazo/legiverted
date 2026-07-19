from __future__ import annotations

import re
import unicodedata

from legiverted.models import NormalizationConfig

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WITHIN_PAGE_HYPHEN_RE = re.compile(r"(?<=\w)-\n(?=[a-z])")


def normalize_text(text: str, config: NormalizationConfig) -> str:
    normalized = unicodedata.normalize(config.unicode_form, text)
    if config.replace_nonbreaking_spaces:
        normalized = normalized.replace("\u00a0", " ").replace("\u202f", " ")
    if config.remove_control_characters:
        normalized = _CONTROL_RE.sub("", normalized)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    if config.dehyphenate_within_page:
        normalized = _WITHIN_PAGE_HYPHEN_RE.sub("", normalized)
    normalized = "\n".join(line.rstrip() for line in normalized.splitlines())
    normalized = re.sub(r"\n{4,}", "\n\n\n", normalized)
    return normalized.strip()
