from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise
from statistics import median
from typing import Any, Literal, cast

from legiverted.models import BoundingBox, PageRecord, TextBlock
from legiverted.reconcile.matching import (
    DoclingAlignmentItem,
    NativeAlignmentItem,
    SemanticMappingRecord,
    align_docling_to_native,
)

BlockRole = Literal[
    "title",
    "author",
    "byline",
    "affiliation",
    "abstract",
    "heading",
    "body",
    "list",
    "caption",
    "table_text",
    "figure_text",
    "raster_text",
    "equation",
    "footnote",
    "header",
    "footer",
    "page_number",
    "sidebar",
    "stamp",
    "advertisement",
    "unknown",
]
SemanticOrderSource = Literal["docling", "geometric_fallback", "native_single_column"]

ALL_BLOCK_ROLES: frozenset[str] = frozenset(
    {
        "title",
        "author",
        "byline",
        "affiliation",
        "abstract",
        "heading",
        "body",
        "list",
        "caption",
        "table_text",
        "figure_text",
        "raster_text",
        "equation",
        "footnote",
        "header",
        "footer",
        "page_number",
        "sidebar",
        "stamp",
        "advertisement",
        "unknown",
    }
)

# These roles are evidence, but are not scholarly content.  They remain in the
# reconciled records and can be shown in overlays; retrieval excludes them by
# default.
DEFAULT_FURNITURE_ROLES: frozenset[BlockRole] = frozenset(
    {"header", "footer", "page_number", "stamp", "advertisement"}
)

# These records remain auditable semantic/evidence records, but their placement
# must not be mistaken for a body-column reversal.  Notes and captions are
# commonly deferred around a figure or the page foot while the article body
# itself remains strictly left-to-right.
_AUXILIARY_ORDER_ROLES: frozenset[BlockRole] = frozenset(
    {
        "author",
        "byline",
        "affiliation",
        "caption",
        "table_text",
        "figure_text",
        "footnote",
        "header",
        "footer",
        "page_number",
        "sidebar",
        "stamp",
        "advertisement",
    }
)

_PAGE_NUMBER_RE = re.compile(r"^(?:\d{1,7}|[ivxlcdm]{1,12})$", re.IGNORECASE)
_CAPTION_RE = re.compile(
    r"^(?:fig(?:ure)?|table|scheme|box|algorithm)\b\s*(?:[.:]|\d|[ivxlcdm]+\b)",
    re.IGNORECASE,
)
_HEADING_RE = re.compile(
    r"^(?:(?:\d+(?:\.\d+)*|[ivxlcdm]+)[.)]?\s+)?"
    r"(?:abstract|summary|introduction|background|related work|methods?|materials?|results?|"
    r"discussion|conclusions?|limitations?|references|bibliography|acknowledg(?:e)?ments?|"
    r"appendix|supplement(?:ary)?)\b",
    re.IGNORECASE,
)
_LIST_RE = re.compile(r"^(?:[\u2022\u25cf\u25aa*-]|\(?\d+[.)]|\(?[a-z][.)])\s+", re.IGNORECASE)
_FOOTNOTE_MARKER_RE = re.compile(r"^(?:[*\u2020\u2021]|\d{1,3}(?=[A-Z]))")
_NUMBERED_HEADING_RE = re.compile(r"^\d+(?:\.\d+)*[.)]?\s+[A-Z][^\n]{0,140}$")
_BYLINE_RE = re.compile(r"^by\s+", re.IGNORECASE)
_AFFILIATION_RE = re.compile(
    r"(?:\b(?:university|college|department|institute|laborator(?:y|ies)|school|faculty|"
    r"centre|center|research group)\b|@|https?://|\b(?-i:[A-Z]{2,3})\s+\d{4,6}\b)",
    re.IGNORECASE,
)
_STRONG_AFFILIATION_RE = re.compile(
    r"(?:\b(?:university|college|department|institute|laborator(?:y|ies)|school|faculty|"
    r"centre|center|research group)\b|@|https?://|\bcorrespondence\s+to\b)",
    re.IGNORECASE,
)
_AUTHOR_CONNECTOR_RE = re.compile(r"(?:,|\band\b|\b&\b)", re.IGNORECASE)
_TABLEISH_RE = re.compile(r"(?:\t| {3,}|\|)")
_ADVERTISEMENT_RE = re.compile(
    r"(?:learn\s+more|visit\s+springer|springer\s+nature|check\s+for\s+updates|"
    r"download\s+the\s+app|advertisement|crossmark)",
    re.IGNORECASE,
)
_EQUATION_SYMBOL_RE = re.compile(
    r"[=\u2211\u220f\u222b\u221a\u221e\u2264\u2265\u00b1\u00d7\u00f7"
    r"\u2202\u2207\u03b1-\u03c9\u0391-\u03a9_^{}\\]"
)
_KNOWN_FURNITURE_RE = re.compile(
    r"(?:^proceedings\s+of\s+the\b.*\bcopyright\b|"
    r"\bpmlr\s+\d+\b.*\bcopyright\b|"
    r"^transactions\s+of\s+the\s+association\s+for\s+computational\s+linguistics\b|"
    r"^action\s+editor\s*:|"
    r"^review\s+research\b|"
    r"\bvol\.?\s*\d+\b.*\bnature\b)",
    re.IGNORECASE | re.DOTALL,
)
_KNOWN_HEADER_RE = re.compile(
    r"^(?:review(?:\s+research)?|https?://doi\.org/\S+)$",
    re.IGNORECASE,
)
_DIGIT_RE = re.compile(r"\d+")
_WHITESPACE_RE = re.compile(r"\s+")
_NONWORD_RE = re.compile(r"[^\w]+", re.UNICODE)


@dataclass(frozen=True)
class DoclingOrderElement:
    """A small, converter-independent reading-order hint for one physical page.

    Coordinates must use the same top-left physical-page coordinate system as
    :class:`TextBlock`.  A Docling node may map to more than one native block;
    this is intentional because native extraction often fragments paragraphs.
    """

    element_id: str
    page_number: int
    order_index: int
    text: str = ""
    bbox: BoundingBox | None = None
    role: BlockRole | None = None
    confidence: float = 1.0


@dataclass(frozen=True)
class SemanticRegion:
    region_id: str
    y0: float
    y1: float
    column_count: int
    split_x: float | None
    block_ids: tuple[str, ...]
    confidence: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "region_id": self.region_id,
            "y0": self.y0,
            "y1": self.y1,
            "column_count": self.column_count,
            "split_x": self.split_x,
            "block_ids": list(self.block_ids),
            "confidence": self.confidence,
        }


@dataclass(frozen=True)
class ReconciledSemanticBlock:
    block_id: str
    page_number: int
    text: str
    bbox: BoundingBox
    physical_order_index: int
    semantic_order_index: int
    semantic_order_source: SemanticOrderSource
    semantic_order_confidence: float
    role: BlockRole
    included_in_semantic_chunks: bool
    region_id: str
    column_index: int | None
    evidence_block_ids: tuple[str, ...]
    evidence_bboxes: tuple[BoundingBox, ...]
    docling_element_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "block_id": self.block_id,
            "page_number": self.page_number,
            "text": self.text,
            "bbox": self.bbox.as_list(),
            "physical_order_index": self.physical_order_index,
            "semantic_order_index": self.semantic_order_index,
            "semantic_order_source": self.semantic_order_source,
            "semantic_order_confidence": self.semantic_order_confidence,
            "role": self.role,
            "included_in_semantic_chunks": self.included_in_semantic_chunks,
            "region_id": self.region_id,
            "column_index": self.column_index,
            "evidence_block_ids": list(self.evidence_block_ids),
            "evidence_bboxes": [bbox.as_list() for bbox in self.evidence_bboxes],
            "docling_element_ids": list(self.docling_element_ids),
        }


@dataclass(frozen=True)
class ReadingOrderMetrics:
    detected_column_count: int
    physical_column_transitions: int
    semantic_column_transitions: int
    docling_mapping_ratio: float
    geometric_column_transitions: int
    docling_candidate_column_transitions: int
    docling_candidate_forward_columns: bool
    docling_order_accepted: bool
    docling_rejection_reason: str | None
    unresolved_evidence_block_count: int
    unresolved_docling_element_count: int
    low_confidence_block_count: int
    column_interleaving_risk: bool
    semantic_order_reliable: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "detected_column_count": self.detected_column_count,
            "physical_column_transitions": self.physical_column_transitions,
            "semantic_column_transitions": self.semantic_column_transitions,
            "docling_mapping_ratio": self.docling_mapping_ratio,
            "geometric_column_transitions": self.geometric_column_transitions,
            "docling_candidate_column_transitions": self.docling_candidate_column_transitions,
            "docling_candidate_forward_columns": self.docling_candidate_forward_columns,
            "docling_order_accepted": self.docling_order_accepted,
            "docling_rejection_reason": self.docling_rejection_reason,
            "unresolved_evidence_block_count": self.unresolved_evidence_block_count,
            "unresolved_docling_element_count": self.unresolved_docling_element_count,
            "low_confidence_block_count": self.low_confidence_block_count,
            "column_interleaving_risk": self.column_interleaving_risk,
            "semantic_order_reliable": self.semantic_order_reliable,
        }


@dataclass(frozen=True)
class ReconciledSemanticPage:
    page_number: int
    width: float
    height: float
    blocks: tuple[ReconciledSemanticBlock, ...]
    regions: tuple[SemanticRegion, ...]
    omitted_evidence_block_ids: tuple[str, ...]
    unresolved_evidence_block_ids: tuple[str, ...]
    unresolved_docling_element_ids: tuple[str, ...]
    mapping_records: tuple[SemanticMappingRecord, ...]
    metrics: ReadingOrderMetrics

    @property
    def semantic_block_ids(self) -> tuple[str, ...]:
        return tuple(block.block_id for block in self.blocks if block.included_in_semantic_chunks)

    @property
    def semantic_text(self) -> str:
        return "\n\n".join(
            block.text.strip()
            for block in self.blocks
            if block.included_in_semantic_chunks and block.text.strip()
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_number": self.page_number,
            "width": self.width,
            "height": self.height,
            "blocks": [block.to_dict() for block in self.blocks],
            "regions": [region.to_dict() for region in self.regions],
            "semantic_block_ids": list(self.semantic_block_ids),
            "omitted_evidence_block_ids": list(self.omitted_evidence_block_ids),
            "unresolved_evidence_block_ids": list(self.unresolved_evidence_block_ids),
            "unresolved_docling_element_ids": list(self.unresolved_docling_element_ids),
            "mapping_records": [record.to_dict() for record in self.mapping_records],
            "metrics": self.metrics.to_dict(),
        }


@dataclass(frozen=True)
class ReconciledSemanticDocument:
    pages: tuple[ReconciledSemanticPage, ...]
    repeated_furniture_block_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "pages": [page.to_dict() for page in self.pages],
            "repeated_furniture_block_ids": list(self.repeated_furniture_block_ids),
        }


@dataclass(frozen=True)
class _Split:
    x: float
    confidence: float


@dataclass(frozen=True)
class _PlacedBlock:
    block: TextBlock
    region_id: str
    column_index: int | None
    source: SemanticOrderSource
    confidence: float


def _clean_text(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text).strip()


def _normalized_match_text(text: str) -> str:
    return _NONWORD_RE.sub(" ", _clean_text(text).casefold()).strip()


def _furniture_fingerprint(text: str) -> str:
    normalized = _normalized_match_text(text)
    normalized = _DIGIT_RE.sub("#", normalized)
    return _WHITESPACE_RE.sub(" ", normalized).strip()


def _box_width(block: TextBlock) -> float:
    return max(0.0, block.bbox.x1 - block.bbox.x0)


def _box_height(block: TextBlock) -> float:
    return max(0.0, block.bbox.y1 - block.bbox.y0)


def _center_x(block: TextBlock) -> float:
    return (block.bbox.x0 + block.bbox.x1) / 2.0


def _center_y(block: TextBlock) -> float:
    return (block.bbox.y0 + block.bbox.y1) / 2.0


def _mean_font_size(block: TextBlock) -> float | None:
    sizes = [
        span.size
        for line in block.lines
        for span in line.spans
        if span.size is not None and span.size > 0
    ]
    return sum(sizes) / len(sizes) if sizes else None


def _bold_text_ratio(block: TextBlock) -> float:
    total_characters = 0
    bold_characters = 0
    for line in block.lines:
        for span in line.spans:
            character_count = len(span.text)
            total_characters += character_count
            if (span.flags or 0) & 16:
                bold_characters += character_count
    return bold_characters / total_characters if total_characters else 0.0


def _page_median_font_size(blocks: Sequence[TextBlock]) -> float | None:
    sizes = [size for block in blocks if (size := _mean_font_size(block)) is not None]
    return median(sizes) if sizes else None


def _looks_vertical(block: TextBlock, page_width: float) -> bool:
    width = _box_width(block)
    height = _box_height(block)
    return (
        height >= max(width * 2.8, 30.0)
        and width <= page_width * 0.13
        and (block.bbox.x0 <= page_width * 0.08 or block.bbox.x1 >= page_width * 0.92)
    )


def detect_repeated_furniture(pages: Sequence[PageRecord]) -> dict[str, BlockRole]:
    """Find recurring edge text without deleting it from the evidence layer.

    Digits are folded in fingerprints so running footer page numbers can still
    identify a recurring footer template.  Exact numeric-only edge blocks are
    classified as page numbers before recurrence is considered.
    """

    if not pages:
        return {}
    occurrences: dict[str, set[int]] = defaultdict(set)
    blocks_by_fingerprint: dict[str, list[tuple[PageRecord, TextBlock]]] = defaultdict(list)

    for page in pages:
        for block in page.blocks:
            text = _clean_text(block.text)
            if not text or block.block_type != "text":
                continue
            at_top = block.bbox.y1 <= page.height * 0.14
            at_bottom = block.bbox.y0 >= page.height * 0.86
            at_side = _looks_vertical(block, page.width)
            if not (at_top or at_bottom or at_side):
                continue
            fingerprint = _furniture_fingerprint(text)
            if not fingerprint:
                continue
            occurrences[fingerprint].add(page.page_number)
            blocks_by_fingerprint[fingerprint].append((page, block))

    minimum_pages = 2 if len(pages) <= 4 else max(2, math.ceil(len(pages) * 0.35))
    repeated = {
        fingerprint
        for fingerprint, page_numbers in occurrences.items()
        if len(page_numbers) >= minimum_pages
    }
    roles: dict[str, BlockRole] = {}
    for fingerprint in repeated:
        for page, block in blocks_by_fingerprint[fingerprint]:
            text = _clean_text(block.text).strip("-\u2013\u2014\u00b7\u2022 ")
            if _PAGE_NUMBER_RE.fullmatch(text):
                role: BlockRole = "page_number"
            elif _looks_vertical(block, page.width):
                role = "stamp"
            elif block.bbox.y1 <= page.height * 0.14:
                role = "header"
            else:
                role = "footer"
            roles[block.block_id] = role
    return roles


def _docling_role(role: str | None) -> BlockRole | None:
    if role is None:
        return None
    normalized = role.strip().casefold().replace("-", "_").replace(" ", "_")
    aliases: dict[str, BlockRole] = {
        "text": "body",
        "paragraph": "body",
        "section_header": "heading",
        "section_heading": "heading",
        "page_header": "header",
        "page_footer": "footer",
        "picture": "figure_text",
        "figure": "figure_text",
        "table": "table_text",
        "table_caption": "caption",
        "figure_caption": "caption",
        "formula": "equation",
        "list_item": "list",
    }
    if normalized in aliases:
        return aliases[normalized]
    if normalized in ALL_BLOCK_ROLES:
        return cast(BlockRole, normalized)
    return None


def classify_block_roles(
    blocks: Sequence[TextBlock],
    page_width: float,
    page_height: float,
    *,
    repeated_furniture: Mapping[str, BlockRole] | None = None,
    docling_roles: Mapping[str, BlockRole] | None = None,
) -> dict[str, BlockRole]:
    """Classify native evidence blocks using only deterministic local signals."""

    repeated_furniture = repeated_furniture or {}
    docling_roles = docling_roles or {}
    median_font = _page_median_font_size(blocks)
    roles: dict[str, BlockRole] = {}

    for block in blocks:
        text = _clean_text(block.text)
        stripped_edge_text = text.strip("-\u2013\u2014\u00b7\u2022 ")
        font_size = _mean_font_size(block)
        width_ratio = _box_width(block) / max(page_width, 1.0)
        top_ratio = block.bbox.y0 / max(page_height, 1.0)
        bottom_ratio = block.bbox.y1 / max(page_height, 1.0)

        role = repeated_furniture.get(block.block_id)
        if role is None and top_ratio <= 0.15 and _KNOWN_HEADER_RE.match(text):
            role = "header"
        if role is None and top_ratio >= 0.70 and _KNOWN_FURNITURE_RE.search(text):
            role = "footer"
        if role is None:
            docling_role = docling_roles.get(block.block_id)
            # A picture-provenance label is the one Docling role that is safe
            # to accept before native lexical checks. Other labels can be
            # assigned to a nearby native block when a provenance box overlaps
            # several elements, so they are treated as corroborating signals
            # rather than unconditional truth.
            if docling_role in {"figure_text", "equation"}:
                role = docling_role
        if role is not None:
            roles[block.block_id] = role
            continue
        if block.block_type != "text" or not text:
            roles[block.block_id] = "unknown"
        elif _PAGE_NUMBER_RE.fullmatch(stripped_edge_text) and (
            bottom_ratio >= 0.90 or top_ratio <= 0.08
        ):
            roles[block.block_id] = "page_number"
        elif _looks_vertical(block, page_width):
            roles[block.block_id] = "stamp"
        elif (
            top_ratio <= 0.055
            and width_ratio < 0.75
            and (font_size is None or median_font is None or font_size <= median_font)
        ):
            roles[block.block_id] = "header"
        elif bottom_ratio >= 0.965:
            roles[block.block_id] = "footer"
        elif _ADVERTISEMENT_RE.search(text) and (top_ratio >= 0.55 or width_ratio >= 0.60):
            roles[block.block_id] = "advertisement"
        elif _CAPTION_RE.match(text):
            roles[block.block_id] = "caption"
        elif (text.casefold().startswith(("abstract", "summary")) and top_ratio <= 0.55) or (
            block.page_number == 1
            and 0.15 <= top_ratio <= 0.55
            and width_ratio >= 0.72
            and len(text) >= 150
            and _bold_text_ratio(block) >= 0.65
        ):
            roles[block.block_id] = "abstract"
        elif _BYLINE_RE.match(text):
            roles[block.block_id] = "byline"
        elif _AFFILIATION_RE.search(text) and (
            "correspondence to" in text.casefold()
            or (
                block.page_number == 1
                and (top_ratio <= 0.48 or len(_AFFILIATION_RE.findall(text)) >= 2)
            )
        ):
            roles[block.block_id] = "affiliation"
        elif (
            _NUMBERED_HEADING_RE.match(text)
            and len(text.split()) <= 16
            and font_size is not None
            and median_font is not None
            and font_size >= median_font * 0.95
        ):
            roles[block.block_id] = "heading"
        elif _LIST_RE.match(text):
            roles[block.block_id] = "list"
        elif (
            len(text) <= 500
            and len(_EQUATION_SYMBOL_RE.findall(text)) >= 2
            and (
                sum(character.isalpha() for character in text) / max(1, len(text)) < 0.62
                or re.search(r"\(\d{1,3}\)\s*$", text)
            )
        ):
            roles[block.block_id] = "equation"
        elif (
            top_ratio >= 0.72
            and font_size is not None
            and median_font is not None
            and (
                (font_size <= median_font * 0.98 and _box_height(block) <= page_height * 0.09)
                or (font_size <= median_font * 1.02 and _FOOTNOTE_MARKER_RE.match(text))
            )
        ):
            roles[block.block_id] = "footnote"
        elif _HEADING_RE.match(text):
            roles[block.block_id] = "heading"
        elif (
            top_ratio <= 0.30
            and font_size is not None
            and median_font is not None
            and font_size >= median_font * 1.45
            and len(text) <= 300
        ):
            roles[block.block_id] = "title"
        elif (
            len(text) <= 100
            and len(text.split()) <= 12
            and not text.endswith((".", "?", "!"))
            and (
                (
                    font_size is not None
                    and median_font is not None
                    and font_size >= median_font * 1.15
                )
                or (text.isupper() and any(character.isalpha() for character in text))
            )
        ):
            roles[block.block_id] = "heading"
        elif (
            top_ratio <= 0.36
            and (
                len(text) <= 240
                or (block.page_number == 1 and top_ratio <= 0.30 and len(text) <= 1_200)
            )
            and _AUTHOR_CONNECTOR_RE.search(text)
            and not text.endswith((".", "?", "!"))
        ):
            roles[block.block_id] = "author"
        elif _TABLEISH_RE.search(block.text) and len(text.split()) >= 4:
            roles[block.block_id] = "table_text"
        elif width_ratio <= 0.17 and (
            block.bbox.x0 <= page_width * 0.08 or block.bbox.x1 >= page_width * 0.92
        ):
            roles[block.block_id] = "sidebar"
        else:
            roles[block.block_id] = "body"
    return roles


def _refine_contextual_roles(
    ordered: Sequence[_PlacedBlock],
    roles: Mapping[str, BlockRole],
    page_width: float,
    page_height: float,
    *,
    page_number: int,
) -> dict[str, BlockRole]:
    """Use neighbouring scholarly structure to refine ambiguous page-one roles."""

    refined = dict(roles)
    if page_number != 1 or not ordered:
        return refined

    content = [
        item
        for item in ordered
        if refined.get(item.block.block_id) not in DEFAULT_FURNITURE_ROLES
        and _clean_text(item.block.text)
    ]
    abstract_index = next(
        (
            index
            for index, item in enumerate(content)
            if re.match(r"^(?:abstract|summary)\b", _clean_text(item.block.text), re.IGNORECASE)
            and len(_clean_text(item.block.text)) <= 80
        ),
        None,
    )
    if abstract_index is None:
        return refined

    abstract_marker = content[abstract_index]
    refined[abstract_marker.block.block_id] = "abstract"
    for item in content[abstract_index + 1 :]:
        text = _clean_text(item.block.text)
        if (_HEADING_RE.match(text) or _NUMBERED_HEADING_RE.match(text)) and not re.match(
            r"^(?:abstract|summary)\b", text, re.IGNORECASE
        ):
            break
        block_id = item.block.block_id
        if refined.get(block_id) in {"body", "author", "affiliation", "unknown"}:
            refined[block_id] = "abstract"

    before_abstract = content[:abstract_index]
    median_font = _page_median_font_size([item.block for item in content])
    largest_font = max(
        (_mean_font_size(item.block) or 0.0 for item in before_abstract),
        default=0.0,
    )
    for item in before_abstract:
        block = item.block
        block_id = block.block_id
        text = _clean_text(block.text)
        font_size = _mean_font_size(block)
        top_ratio = block.bbox.y0 / max(page_height, 1.0)
        if _AFFILIATION_RE.search(text):
            refined[block_id] = "affiliation"
        elif (
            top_ratio <= 0.30
            and font_size is not None
            and median_font is not None
            and font_size >= max(median_font * 1.20, largest_font * 0.75)
        ):
            refined[block_id] = "title"
        elif refined.get(block_id) not in {"caption", "footnote"}:
            # Remaining text between the title zone and an explicit Abstract
            # heading is the byline/author group, even when names lack commas.
            refined[block_id] = "author"

    return refined


def _normalize_auxiliary_order(
    ordered: Sequence[_PlacedBlock],
    roles: Mapping[str, BlockRole],
    page_height: float,
    *,
    page_number: int,
) -> list[_PlacedBlock]:
    """Keep affiliations near the byline and defer bottom notes until body text ends."""

    result = list(ordered)
    if page_number == 1:
        abstract_position = next(
            (
                index
                for index, item in enumerate(result)
                if roles.get(item.block.block_id) == "abstract"
                and re.match(
                    r"^(?:abstract|summary)\b",
                    _clean_text(item.block.text),
                    re.IGNORECASE,
                )
            ),
            None,
        )
        if abstract_position is not None:
            affiliations = [
                item
                for item in result
                if roles.get(item.block.block_id) == "affiliation"
                and item.block.bbox.y0 < page_height * 0.88
                and _STRONG_AFFILIATION_RE.search(_clean_text(item.block.text))
            ]
            if affiliations:
                affiliation_ids = {item.block.block_id for item in affiliations}
                result = [item for item in result if item.block.block_id not in affiliation_ids]
                abstract_position = next(
                    index
                    for index, item in enumerate(result)
                    if roles.get(item.block.block_id) == "abstract"
                    and re.match(
                        r"^(?:abstract|summary)\b",
                        _clean_text(item.block.text),
                        re.IGNORECASE,
                    )
                )
                affiliations.sort(key=lambda item: (item.block.bbox.y0, item.block.bbox.x0))
                result[abstract_position:abstract_position] = affiliations

    deferred = [
        item
        for item in result
        if item.block.bbox.y0 >= page_height * 0.70
        and roles.get(item.block.block_id) in {"footnote", "footer", "page_number"}
    ]
    if deferred:
        deferred_ids = {item.block.block_id for item in deferred}
        result = [item for item in result if item.block.block_id not in deferred_ids]
        deferred.sort(key=lambda item: (item.block.bbox.y0, item.block.bbox.x0))
        result.extend(deferred)
    return result


def _detect_column_split(blocks: Sequence[TextBlock], page_width: float) -> _Split | None:
    def is_centered_separator_or_marker(block: TextBlock) -> bool:
        """Ignore centered furniture when estimating recurring column centers.

        Scholarly first pages commonly contain author/affiliation lines and
        bottom publication furniture that are narrower than our general
        full-width cutoff but still span the gutter.  A centered page number is
        the opposite extreme: very narrow, yet equally capable of creating a
        spurious third center cluster.  Both belong in the later bridge/marker
        ordering step, not in the evidence used to infer column centers.
        """

        width_ratio = _box_width(block) / max(page_width, 1.0)
        centered = abs(_center_x(block) - page_width / 2.0) <= page_width * 0.12
        return centered and (width_ratio >= 0.38 or width_ratio <= 0.08)

    candidates = [
        block
        for block in blocks
        if block.block_type == "text"
        and _clean_text(block.text)
        and _box_width(block) <= page_width * 0.58
        and not _looks_vertical(block, page_width)
        and not is_centered_separator_or_marker(block)
    ]
    if len(candidates) < 2:
        return None
    centers = sorted(
        ((_center_x(block), block) for block in candidates),
        key=lambda item: (item[0], item[1].bbox.x0, item[1].block_index),
    )
    best: tuple[float, _Split] | None = None
    for index in range(1, len(centers)):
        center_gap = centers[index][0] - centers[index - 1][0]
        if center_gap < max(24.0, page_width * 0.10):
            continue
        left = [entry[1] for entry in centers[:index]]
        right = [entry[1] for entry in centers[index:]]
        left_center = median(_center_x(block) for block in left)
        right_center = median(_center_x(block) for block in right)
        center_separation = (right_center - left_center) / max(page_width, 1.0)
        if center_separation < 0.22:
            continue
        # Extreme edges are unstable when a normal paragraph protrudes a few
        # points into the gutter or a short heading sits near it.  Median inner
        # edges recover the recurring column boundary while preserving the
        # actual boxes for subsequent bridge detection and provenance.
        left_edge = median(block.bbox.x1 for block in left)
        right_edge = median(block.bbox.x0 for block in right)
        split_x = (
            (left_edge + right_edge) / 2.0
            if right_edge > left_edge
            else (centers[index - 1][0] + centers[index][0]) / 2.0
        )
        crossing = sum(
            1
            for block in candidates
            if block.bbox.x0 < split_x - page_width * 0.015
            and block.bbox.x1 > split_x + page_width * 0.015
        )
        balance = min(len(left), len(right)) / max(len(left), len(right))
        gutter_ratio = max(0.0, right_edge - left_edge) / max(page_width, 1.0)
        confidence = min(
            0.96,
            0.48
            + min(center_separation, 0.50) * 0.55
            + min(gutter_ratio, 0.15) * 0.75
            + balance * 0.12
            - crossing / len(candidates) * 0.30,
        )
        score = confidence + min(center_gap / max(page_width, 1.0), 0.5) * 0.15
        if confidence >= 0.62 and (best is None or score > best[0]):
            best = (score, _Split(x=split_x, confidence=confidence))
    return best[1] if best is not None else None


def _merge_vertical_intervals(
    blocks: Sequence[TextBlock], tolerance: float
) -> list[tuple[float, float]]:
    intervals: list[tuple[float, float]] = []
    for block in sorted(blocks, key=lambda item: (item.bbox.y0, item.bbox.y1)):
        if intervals and block.bbox.y0 <= intervals[-1][1] + tolerance:
            intervals[-1] = (intervals[-1][0], max(intervals[-1][1], block.bbox.y1))
        else:
            intervals.append((block.bbox.y0, block.bbox.y1))
    return intervals


def _semantic_geometry(
    blocks: Sequence[TextBlock], page_width: float, page_height: float
) -> tuple[list[_PlacedBlock], list[SemanticRegion]]:
    placed: list[_PlacedBlock] = []
    regions: list[SemanticRegion] = []
    region_counter = 0

    def add_region(
        region_blocks: Sequence[TextBlock],
        *,
        columns: int,
        split: _Split | None,
        force_fallback: bool,
    ) -> None:
        nonlocal region_counter
        if not region_blocks:
            return
        region_counter += 1
        region_id = f"R{region_counter:03d}"
        if columns == 1:
            ordered = sorted(
                region_blocks, key=lambda item: (item.bbox.y0, item.bbox.x0, item.block_index)
            )
            source: SemanticOrderSource = (
                "geometric_fallback" if force_fallback else "native_single_column"
            )
            confidence = 0.88 if force_fallback else 0.97
            for block in ordered:
                placed.append(
                    _PlacedBlock(
                        block=block,
                        region_id=region_id,
                        column_index=0,
                        source=source,
                        confidence=confidence,
                    )
                )
        else:
            assert split is not None
            left = [block for block in region_blocks if _center_x(block) <= split.x]
            right = [block for block in region_blocks if _center_x(block) > split.x]
            ordered = [
                *sorted(left, key=lambda item: (item.bbox.y0, item.bbox.x0, item.block_index)),
                *sorted(right, key=lambda item: (item.bbox.y0, item.bbox.x0, item.block_index)),
            ]
            confidence = split.confidence
            left_ids = {block.block_id for block in left}
            for block in ordered:
                placed.append(
                    _PlacedBlock(
                        block=block,
                        region_id=region_id,
                        column_index=0 if block.block_id in left_ids else 1,
                        source="geometric_fallback",
                        confidence=confidence,
                    )
                )
        region_confidence = (
            split.confidence if split is not None else (0.88 if force_fallback else 0.97)
        )
        regions.append(
            SemanticRegion(
                region_id=region_id,
                y0=min(block.bbox.y0 for block in region_blocks),
                y1=max(block.bbox.y1 for block in region_blocks),
                column_count=columns,
                split_x=split.x if split is not None else None,
                block_ids=tuple(item.block_id for item in ordered),
                confidence=region_confidence,
            )
        )

    def order_band(region_blocks: Sequence[TextBlock], depth: int = 0) -> None:
        if not region_blocks:
            return
        split = _detect_column_split(region_blocks, page_width)
        if split is None:
            # A dense figure/table can populate the horizontal center with many
            # small labels and hide the clear two-column body beneath it.  A
            # short, broad caption or heading is still a reliable vertical
            # separator, so segment around it before declaring the whole page
            # single-column and retry column detection within each band.
            broad_candidates = [
                block
                for block in region_blocks
                if block.block_type == "text"
                and _clean_text(block.text)
                and _box_width(block) >= page_width * 0.72
                and (block.bbox.y1 - block.bbox.y0) <= page_height * 0.12
                and not _looks_vertical(block, page_width)
            ]
            broad_separators = [
                separator
                for separator in broad_candidates
                if _detect_column_split(
                    [
                        block
                        for block in region_blocks
                        if block.block_id != separator.block_id
                        and _center_y(block) < separator.bbox.y0
                    ],
                    page_width,
                )
                is not None
                or _detect_column_split(
                    [
                        block
                        for block in region_blocks
                        if block.block_id != separator.block_id
                        and _center_y(block) > separator.bbox.y1
                    ],
                    page_width,
                )
                is not None
            ]
            if broad_separators and depth < 5:
                intervals = _merge_vertical_intervals(
                    broad_separators, tolerance=page_height * 0.008
                )
                separator_ids = {block.block_id for block in broad_separators}
                remaining = [
                    block for block in region_blocks if block.block_id not in separator_ids
                ]
                for y0, y1 in intervals:
                    separator_midpoint = (y0 + y1) / 2.0
                    before = [block for block in remaining if _center_y(block) < separator_midpoint]
                    order_band(before, depth + 1)
                    before_ids = {block.block_id for block in before}
                    remaining = [block for block in remaining if block.block_id not in before_ids]
                    crossing = [
                        block
                        for block in broad_separators
                        if block.bbox.y0 <= y1 and block.bbox.y1 >= y0
                    ]
                    add_region(crossing, columns=1, split=None, force_fallback=True)
                order_band(remaining, depth + 1)
                return
            add_region(region_blocks, columns=1, split=None, force_fallback=depth > 0)
            return

        bridge_margin = page_width * 0.025

        def spans_gutter(block: TextBlock) -> bool:
            width = _box_width(block)
            left_penetration = split.x - block.bbox.x0
            right_penetration = block.bbox.x1 - split.x
            # A genuine separator occupies a meaningful portion of both
            # columns.  A long column paragraph may overshoot the inferred
            # gutter slightly; proportional bilateral penetration prevents it
            # from fragmenting the entire page into vertical bands.
            required_penetration = max(bridge_margin, width * 0.12)
            return (
                left_penetration >= required_penetration
                and right_penetration >= required_penetration
                and width >= page_width * 0.38
            )

        bridges = [block for block in region_blocks if spans_gutter(block)]
        if not bridges or depth >= 5:
            add_region(region_blocks, columns=2, split=split, force_fallback=True)
            return

        intervals = _merge_vertical_intervals(bridges, tolerance=page_height * 0.008)
        bridge_ids = {block.block_id for block in bridges}
        remainder = [block for block in region_blocks if block.block_id not in bridge_ids]
        remaining = list(remainder)
        for y0, y1 in intervals:
            separator_midpoint = (y0 + y1) / 2.0
            before = [block for block in remaining if _center_y(block) < separator_midpoint]
            order_band(before, depth + 1)
            before_ids = {block.block_id for block in before}
            remaining = [block for block in remaining if block.block_id not in before_ids]
            crossing = [block for block in bridges if block.bbox.y0 <= y1 and block.bbox.y1 >= y0]
            add_region(crossing, columns=1, split=None, force_fallback=True)
        order_band(remaining, depth + 1)

    # Side stamps are not part of the normal page flow and otherwise distort
    # column detection.  They remain in the reconciled order as an evidence-only
    # terminal region.
    stamps = [block for block in blocks if _looks_vertical(block, page_width)]
    stamp_ids = {block.block_id for block in stamps}
    flow = [block for block in blocks if block.block_id not in stamp_ids]
    order_band(flow)
    if stamps:
        add_region(stamps, columns=1, split=None, force_fallback=True)
    return placed, regions


def _match_docling_elements(
    blocks: Sequence[TextBlock],
    roles: Mapping[str, BlockRole],
    elements: Sequence[DoclingOrderElement],
    page_width: float,
    page_height: float,
) -> tuple[
    dict[str, list[tuple[DoclingOrderElement, float]]],
    set[str],
    tuple[SemanticMappingRecord, ...],
]:
    # A native/geometric page has no Docling reconciliation attempt to audit.
    # Reporting every native block as an unresolved Docling mapping in that case
    # would incorrectly degrade otherwise reliable single-column extraction.
    if not elements:
        return {}, set(), ()

    native_items = [
        NativeAlignmentItem(
            block_id=block.block_id,
            order_index=index,
            text=block.text,
            bbox=block.bbox,
            role=roles.get(block.block_id),
        )
        for index, block in enumerate(blocks)
    ]
    element_by_id = {element.element_id: element for element in elements}
    docling_items = [
        DoclingAlignmentItem(
            element_id=element.element_id,
            order_index=element.order_index,
            text=element.text,
            bbox=element.bbox,
            role=_docling_role(element.role),
            confidence=element.confidence,
        )
        for element in elements
    ]
    page_number = elements[0].page_number if elements else (blocks[0].page_number if blocks else 1)
    alignment = align_docling_to_native(
        native_items,
        docling_items,
        page_number=page_number,
        page_width=page_width,
        page_height=page_height,
    )
    matches: dict[str, list[tuple[DoclingOrderElement, float]]] = defaultdict(list)
    for record in alignment.matched_records:
        for block_id in record.native_block_ids:
            matches[block_id].extend(
                (element_by_id[element_id], record.scores.total)
                for element_id in record.docling_element_ids
            )
    for block_matches in matches.values():
        block_matches.sort(key=lambda item: (item[0].order_index, item[0].element_id))
    return dict(matches), set(alignment.matched_docling_ids), alignment.records


def _insert_unmatched_geometrically(
    geometric: Sequence[_PlacedBlock],
    matches: Mapping[str, Sequence[tuple[DoclingOrderElement, float]]],
) -> list[_PlacedBlock]:
    mapped = [item for item in geometric if item.block.block_id in matches]
    mapped.sort(
        key=lambda item: (
            min(match[0].order_index for match in matches[item.block.block_id]),
            item.block.bbox.y0,
            item.block.bbox.x0,
        )
    )
    ordered = list(mapped)
    geometric_ids = [item.block.block_id for item in geometric]
    for item in geometric:
        if item.block.block_id in matches:
            continue
        geometric_index = geometric_ids.index(item.block.block_id)
        previous_id = next(
            (
                geometric_ids[index]
                for index in range(geometric_index - 1, -1, -1)
                if geometric_ids[index] in matches
            ),
            None,
        )
        next_id = next(
            (
                geometric_ids[index]
                for index in range(geometric_index + 1, len(geometric_ids))
                if geometric_ids[index] in matches
            ),
            None,
        )
        current_ids = [placed.block.block_id for placed in ordered]
        previous_geometric_id = geometric_ids[geometric_index - 1] if geometric_index > 0 else None
        if (
            previous_geometric_id is not None
            and previous_geometric_id in current_ids
            and (
                next_id is None
                or current_ids.index(previous_geometric_id) < current_ids.index(next_id)
            )
        ):
            insertion = current_ids.index(previous_geometric_id) + 1
        elif previous_id is not None and next_id is not None:
            previous_position = current_ids.index(previous_id)
            next_position = current_ids.index(next_id)
            insertion = (
                next_position if previous_position < next_position else previous_position + 1
            )
        elif previous_id is not None:
            insertion = current_ids.index(previous_id) + 1
        elif next_id is not None:
            insertion = current_ids.index(next_id)
        else:
            insertion = len(ordered)
        ordered.insert(insertion, item)
    return ordered


def _column_transition_count(
    items: Sequence[_PlacedBlock],
    roles: Mapping[str, BlockRole] | None = None,
) -> int:
    labels_by_region: dict[str, list[int]] = defaultdict(list)
    for item in items:
        if roles is not None and roles.get(item.block.block_id) in _AUXILIARY_ORDER_ROLES:
            continue
        if item.column_index is not None and item.column_index in {0, 1}:
            labels_by_region[item.region_id].append(item.column_index)
    return sum(
        first != second
        for labels in labels_by_region.values()
        for first, second in pairwise(labels)
    )


def _has_forward_column_sequence(
    items: Sequence[_PlacedBlock],
    roles: Mapping[str, BlockRole] | None = None,
) -> bool:
    labels_by_region: dict[str, list[int]] = defaultdict(list)
    for item in items:
        if roles is not None and roles.get(item.block.block_id) in _AUXILIARY_ORDER_ROLES:
            continue
        if item.column_index in {0, 1}:
            labels = labels_by_region[item.region_id]
            if not labels or labels[-1] != item.column_index:
                labels.append(item.column_index)
    return all(labels in ([0], [1], [0, 1]) for labels in labels_by_region.values())


def _has_forward_region_sequence(
    candidate: Sequence[_PlacedBlock],
    geometric: Sequence[_PlacedBlock],
) -> bool:
    """Reject Docling candidates that reverse or re-enter vertical regions."""

    expected_order: dict[str, int] = {}
    for item in geometric:
        expected_order.setdefault(item.region_id, len(expected_order))
    compressed: list[str] = []
    for item in candidate:
        if not compressed or compressed[-1] != item.region_id:
            compressed.append(item.region_id)
    positions = [expected_order[region_id] for region_id in compressed]
    return len(positions) == len(set(positions)) and positions == sorted(positions)


def _has_monotonic_within_column_order(
    candidate: Sequence[_PlacedBlock],
    geometric: Sequence[_PlacedBlock],
    roles: Mapping[str, BlockRole],
) -> bool:
    """Require Docling to preserve top-down order inside every body column."""

    expected_positions = {item.block.block_id: index for index, item in enumerate(geometric)}
    positions_by_column: dict[tuple[str, int], list[int]] = defaultdict(list)
    for item in candidate:
        if roles.get(item.block.block_id) in _AUXILIARY_ORDER_ROLES:
            continue
        if item.column_index not in {0, 1}:
            continue
        positions_by_column[(item.region_id, item.column_index)].append(
            expected_positions[item.block.block_id]
        )
    return all(positions == sorted(positions) for positions in positions_by_column.values())


def _physical_column_transition_count(
    blocks: Sequence[TextBlock],
    placements: Mapping[str, _PlacedBlock],
    roles: Mapping[str, BlockRole] | None = None,
) -> int:
    physical = [placements[block.block_id] for block in blocks if block.block_id in placements]
    return _column_transition_count(physical, roles)


def reconcile_page(
    blocks: Sequence[TextBlock],
    page_width: float,
    page_height: float,
    *,
    page_number: int | None = None,
    repeated_furniture: Mapping[str, BlockRole] | None = None,
    docling_elements: Sequence[DoclingOrderElement] = (),
    docling_page_complete: bool = False,
    docling_page_reliable: bool = True,
    min_docling_mapping_ratio: float = 0.70,
    min_block_order_confidence: float = 0.65,
    furniture_roles: frozenset[BlockRole] = DEFAULT_FURNITURE_ROLES,
) -> ReconciledSemanticPage:
    """Reconcile native evidence into deterministic, page-safe semantic order.

    Physical and semantic indices are zero based.  Docling ordering is used only
    when the caller confirms full page coverage and the native mapping threshold
    is met.  Otherwise the function records unresolved mappings and uses the
    region-aware geometric result.
    """

    if not 0.0 <= min_docling_mapping_ratio <= 1.0:
        raise ValueError("min_docling_mapping_ratio must be between zero and one")
    if not 0.0 <= min_block_order_confidence <= 1.0:
        raise ValueError("min_block_order_confidence must be between zero and one")
    inferred_page_number = page_number or (blocks[0].page_number if blocks else 1)
    geometric, regions = _semantic_geometry(blocks, page_width, page_height)
    placements = {item.block.block_id: item for item in geometric}

    preliminary_roles = classify_block_roles(
        blocks,
        page_width,
        page_height,
        repeated_furniture=repeated_furniture,
    )
    page_elements = [
        element for element in docling_elements if element.page_number == inferred_page_number
    ]
    matches, matched_element_ids, mapping_records = _match_docling_elements(
        [item.block for item in geometric],
        preliminary_roles,
        page_elements,
        page_width,
        page_height,
    )
    content_blocks = [
        block for block in blocks if preliminary_roles.get(block.block_id) not in furniture_roles
    ]
    order_content_blocks = [
        block
        for block in content_blocks
        if preliminary_roles.get(block.block_id) not in _AUXILIARY_ORDER_ROLES
    ]
    reliably_mapped_content_count = sum(
        block.block_id in matches
        and max(score for _element, score in matches[block.block_id]) >= min_block_order_confidence
        for block in order_content_blocks
    )
    mapping_ratio = (
        reliably_mapped_content_count / len(order_content_blocks) if order_content_blocks else 1.0
    )
    docling_eligible = (
        bool(page_elements)
        and docling_page_complete
        and docling_page_reliable
        and mapping_ratio >= min_docling_mapping_ratio
    )
    docling_candidate = _insert_unmatched_geometrically(geometric, matches)
    geometric_transitions = _column_transition_count(geometric, preliminary_roles)
    docling_candidate_transitions = _column_transition_count(docling_candidate, preliminary_roles)
    docling_candidate_forward = _has_forward_column_sequence(docling_candidate, preliminary_roles)
    docling_candidate_regions_forward = _has_forward_region_sequence(docling_candidate, geometric)
    docling_candidate_columns_monotonic = _has_monotonic_within_column_order(
        docling_candidate, geometric, preliminary_roles
    )
    docling_layout_consistent = (
        docling_candidate_transitions <= geometric_transitions
        and docling_candidate_forward
        and docling_candidate_regions_forward
        and docling_candidate_columns_monotonic
    )
    use_docling = docling_eligible and docling_layout_consistent
    if not page_elements:
        docling_rejection_reason = "no_page_elements"
    elif not docling_page_complete:
        docling_rejection_reason = "page_coverage_incomplete"
    elif not docling_page_reliable:
        docling_rejection_reason = "page_conversion_unreliable"
    elif mapping_ratio < min_docling_mapping_ratio:
        docling_rejection_reason = "mapping_ratio_below_threshold"
    elif not docling_candidate_forward:
        docling_rejection_reason = "candidate_reverses_or_reenters_columns"
    elif not docling_candidate_regions_forward:
        docling_rejection_reason = "candidate_reorders_regions"
    elif not docling_candidate_columns_monotonic:
        docling_rejection_reason = "candidate_reorders_within_column"
    elif not docling_layout_consistent:
        docling_rejection_reason = "candidate_increases_column_transitions"
    else:
        docling_rejection_reason = None
    ordered = docling_candidate if use_docling else list(geometric)

    docling_roles: dict[str, BlockRole] = {}
    for block_id, block_matches in matches.items():
        mapped_roles = [
            role
            for element, _score in block_matches
            if (role := _docling_role(element.role)) is not None
        ]
        if mapped_roles:
            docling_roles[block_id] = Counter(mapped_roles).most_common(1)[0][0]
    roles = classify_block_roles(
        blocks,
        page_width,
        page_height,
        repeated_furniture=repeated_furniture,
        docling_roles=docling_roles,
    )
    roles = _refine_contextual_roles(
        ordered,
        roles,
        page_width,
        page_height,
        page_number=inferred_page_number,
    )
    ordered = _normalize_auxiliary_order(
        ordered,
        roles,
        page_height,
        page_number=inferred_page_number,
    )

    reconciled: list[ReconciledSemanticBlock] = []
    low_confidence_count = 0
    for semantic_index, item in enumerate(ordered):
        block_matches = matches.get(item.block.block_id, [])
        if use_docling and block_matches:
            source: SemanticOrderSource = "docling"
            # Mapping totals already include Docling element confidence.
            best_mapping_score = max(score for _element, score in block_matches)
            confidence = min(0.99, 0.72 + best_mapping_score * 0.27)
        else:
            source = item.source
            confidence = item.confidence
        role = roles[item.block.block_id]
        included_in_semantic_chunks = role not in furniture_roles and bool(item.block.text.strip())
        if (
            included_in_semantic_chunks
            and role not in _AUXILIARY_ORDER_ROLES
            and confidence < min_block_order_confidence
        ):
            low_confidence_count += 1
        reconciled.append(
            ReconciledSemanticBlock(
                block_id=item.block.block_id,
                page_number=inferred_page_number,
                text=item.block.text,
                bbox=item.block.bbox,
                physical_order_index=next(
                    index
                    for index, block in enumerate(blocks)
                    if block.block_id == item.block.block_id
                ),
                semantic_order_index=semantic_index,
                semantic_order_source=source,
                semantic_order_confidence=confidence,
                role=role,
                included_in_semantic_chunks=included_in_semantic_chunks,
                region_id=item.region_id,
                column_index=item.column_index,
                evidence_block_ids=(item.block.block_id,),
                evidence_bboxes=(item.block.bbox,),
                docling_element_ids=tuple(
                    sorted(element.element_id for element, _score in block_matches)
                ),
            )
        )

    unresolved_evidence = tuple(
        block.block_id
        for block in content_blocks
        if page_elements and block.block_id not in matches
    )
    unresolved_docling = tuple(
        element.element_id
        for element in page_elements
        if element.element_id not in matched_element_ids
    )
    physical_transitions = _physical_column_transition_count(blocks, placements, preliminary_roles)
    semantic_transitions = _column_transition_count(ordered, roles)
    detected_columns = max((region.column_count for region in regions), default=1)
    final_content_forward = _has_forward_column_sequence(ordered, roles)
    multi_column_regions = [region for region in regions if region.column_count > 1]
    geometric_regions_confident = all(
        region.confidence >= min_block_order_confidence for region in multi_column_regions
    )
    column_risk = detected_columns > 1 and (
        not final_content_forward or not geometric_regions_confident or low_confidence_count > 0
    )
    semantic_order_reliable = not column_risk and (
        detected_columns == 1 or use_docling or geometric_regions_confident
    )
    metrics = ReadingOrderMetrics(
        detected_column_count=detected_columns,
        physical_column_transitions=physical_transitions,
        semantic_column_transitions=semantic_transitions,
        docling_mapping_ratio=mapping_ratio if page_elements else 0.0,
        geometric_column_transitions=geometric_transitions,
        docling_candidate_column_transitions=docling_candidate_transitions,
        docling_candidate_forward_columns=docling_candidate_forward,
        docling_order_accepted=use_docling,
        docling_rejection_reason=docling_rejection_reason,
        unresolved_evidence_block_count=len(unresolved_evidence),
        unresolved_docling_element_count=len(unresolved_docling),
        low_confidence_block_count=low_confidence_count,
        column_interleaving_risk=column_risk,
        semantic_order_reliable=semantic_order_reliable,
    )
    omitted = tuple(block.block_id for block in reconciled if not block.included_in_semantic_chunks)
    return ReconciledSemanticPage(
        page_number=inferred_page_number,
        width=page_width,
        height=page_height,
        blocks=tuple(reconciled),
        regions=tuple(regions),
        omitted_evidence_block_ids=omitted,
        unresolved_evidence_block_ids=unresolved_evidence,
        unresolved_docling_element_ids=unresolved_docling,
        mapping_records=mapping_records,
        metrics=metrics,
    )


def reconcile_document(
    pages: Sequence[PageRecord],
    *,
    docling_elements_by_page: Mapping[int, Sequence[DoclingOrderElement]] | None = None,
    complete_docling_pages: frozenset[int] = frozenset(),
    reliable_docling_pages: frozenset[int] | None = None,
    min_docling_mapping_ratio: float = 0.70,
    min_block_order_confidence: float = 0.65,
    furniture_roles: frozenset[BlockRole] = DEFAULT_FURNITURE_ROLES,
) -> ReconciledSemanticDocument:
    repeated = detect_repeated_furniture(pages)
    docling_elements_by_page = docling_elements_by_page or {}
    reliable_docling_pages = reliable_docling_pages or complete_docling_pages
    reconciled_pages = tuple(
        reconcile_page(
            page.blocks,
            page.width,
            page.height,
            page_number=page.page_number,
            repeated_furniture=repeated,
            docling_elements=docling_elements_by_page.get(page.page_number, ()),
            docling_page_complete=page.page_number in complete_docling_pages,
            docling_page_reliable=page.page_number in reliable_docling_pages,
            min_docling_mapping_ratio=min_docling_mapping_ratio,
            min_block_order_confidence=min_block_order_confidence,
            furniture_roles=furniture_roles,
        )
        for page in pages
    )
    return ReconciledSemanticDocument(
        pages=reconciled_pages,
        repeated_furniture_block_ids=tuple(sorted(repeated)),
    )


def semantic_blocks(page: ReconciledSemanticPage) -> tuple[ReconciledSemanticBlock, ...]:
    """Return retrieval blocks while retaining omissions on ``page`` for audit."""

    return tuple(block for block in page.blocks if block.included_in_semantic_chunks)


def furniture_contamination(
    page: ReconciledSemanticPage, block_ids: Sequence[str]
) -> tuple[str, ...]:
    """Return evidence-only furniture IDs accidentally included by a chunker."""

    requested = set(block_ids)
    return tuple(
        block.block_id
        for block in page.blocks
        if block.block_id in requested and not block.included_in_semantic_chunks
    )
