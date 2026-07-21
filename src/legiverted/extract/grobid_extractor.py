from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import requests

from legiverted.exceptions import ProcessingError
from legiverted.models import GrobidConfig, ToolStatus
from legiverted.utils import write_jsonl

TEI_NS = {"tei": "http://www.tei-c.org/ns/1.0"}


def _text(element: ET.Element | None) -> str | None:
    if element is None:
        return None
    value = " ".join("".join(element.itertext()).split())
    return value or None


def _parse_references(root: ET.Element) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for index, bibl in enumerate(root.findall(".//tei:listBibl/tei:biblStruct", TEI_NS), start=1):
        title = _text(bibl.find(".//tei:analytic/tei:title", TEI_NS)) or _text(
            bibl.find(".//tei:monogr/tei:title", TEI_NS)
        )
        authors = []
        for author in bibl.findall(".//tei:author", TEI_NS):
            author_text = _text(author)
            if author_text:
                authors.append(author_text)
        doi = None
        for identifier in bibl.findall(".//tei:idno", TEI_NS):
            if str(identifier.attrib.get("type", "")).upper() == "DOI":
                doi = _text(identifier)
                break
        rows.append(
            {
                "reference_id": bibl.attrib.get(
                    "{http://www.w3.org/XML/1998/namespace}id", f"REF-{index:04d}"
                ),
                "title": title,
                "authors": authors,
                "doi": doi,
                "raw_text": _text(bibl),
                "tei_xml": ET.tostring(bibl, encoding="unicode"),
            }
        )
    return rows


def _parse_footnotes(root: ET.Element) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    notes = root.findall(".//tei:note", TEI_NS)
    for index, note in enumerate(notes, start=1):
        place = str(note.attrib.get("place", ""))
        note_type = str(note.attrib.get("type", ""))
        if place not in {"foot", "bottom"} and note_type not in {"footnote", "foot"}:
            continue
        rows.append(
            {
                "footnote_id": note.attrib.get(
                    "{http://www.w3.org/XML/1998/namespace}id", f"FN-{index:04d}"
                ),
                "text": _text(note),
                "place": place or None,
                "type": note_type or None,
                "tei_xml": ET.tostring(note, encoding="unicode"),
            }
        )
    return rows


def _coordinates(element: ET.Element) -> tuple[int | None, list[float] | None]:
    raw = str(element.attrib.get("coords", "")).split(";")[0]
    parts = raw.split(",")
    if len(parts) != 5:
        return None, None
    try:
        page_number = int(parts[0])
        x, y, width, height = (float(value) for value in parts[1:])
    except (TypeError, ValueError):
        return None, None
    return page_number, [x, y, x + width, y + height]


def _parse_notes(root: ET.Element) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    candidates: list[tuple[ET.Element, str]] = [
        (element, "affiliation")
        for element in root.findall(".//tei:teiHeader//tei:affiliation", TEI_NS)
    ]
    for element in root.findall(".//tei:note", TEI_NS):
        note_type = str(element.attrib.get("type", "")).casefold()
        # GROBID uses ``note`` internally for raw bibliography/header strings.
        # Those are already represented by references or header metadata and
        # must not masquerade as scholarly notes.
        if note_type in {"raw_reference", "raw_affiliation", "report_type"}:
            continue
        candidates.append((element, "note"))
    for index, (element, fallback_type) in enumerate(candidates, start=1):
        text = _text(element)
        if not text:
            continue
        note_type = str(element.attrib.get("type", fallback_type))
        place = str(element.attrib.get("place", ""))
        key = (text, note_type, place)
        if key in seen:
            continue
        seen.add(key)
        page_number, bbox = _coordinates(element)
        rows.append(
            {
                "grobid_element_id": element.attrib.get(
                    "{http://www.w3.org/XML/1998/namespace}id", f"GROBID-NOTE-{index:04d}"
                ),
                "text": text,
                "type": note_type or None,
                "place": place or None,
                "page_number": page_number,
                "bbox": bbox,
                "marker": element.attrib.get("n"),
                "tei_xml": ET.tostring(element, encoding="unicode"),
            }
        )
    return rows


def run_grobid(
    input_pdf: Path,
    extractor_dir: Path,
    structured_dir: Path,
    config: GrobidConfig,
) -> tuple[ToolStatus, list[dict[str, Any]], list[dict[str, Any]]]:
    status = ToolStatus(
        name="grobid",
        enabled=config.enabled,
        available=False,
        required=config.required,
        detail="disabled by configuration" if not config.enabled else None,
    )
    if not config.enabled:
        return status, [], []

    endpoint = config.url.rstrip("/") + "/api/processFulltextDocument"
    try:
        health = requests.get(config.url.rstrip("/") + "/api/isalive", timeout=5)
        health.raise_for_status()
        status.available = True
    except requests.RequestException as exc:
        status.detail = f"GROBID service is unavailable at {config.url}: {exc}"
        if config.required:
            raise ProcessingError(status.detail) from exc
        return status, [], []

    try:
        with input_pdf.open("rb") as handle:
            response = requests.post(
                endpoint,
                files={"input": (input_pdf.name, handle, "application/pdf")},
                data={
                    "consolidateHeader": str(config.consolidate_header),
                    "consolidateCitations": str(config.consolidate_citations),
                    "includeRawCitations": "1",
                    "includeRawAffiliations": "1",
                    "teiCoordinates": [
                        "figure",
                        "table",
                        "formula",
                        "ref",
                        "biblStruct",
                        "persName",
                        "affiliation",
                        "note",
                    ],
                },
                timeout=config.timeout_seconds,
            )
        response.raise_for_status()
        extractor_dir.mkdir(parents=True, exist_ok=True)
        tei_path = extractor_dir / "fulltext.tei.xml"
        tei_path.write_bytes(response.content)
        root = ET.fromstring(response.content)
        references = _parse_references(root)
        notes = _parse_notes(root)
        footnotes = [
            note
            for note in notes
            if str(note.get("place") or "") in {"foot", "bottom"}
            or str(note.get("type") or "") in {"footnote", "foot"}
        ]
        write_jsonl(structured_dir / "references.jsonl", references)
        write_jsonl(structured_dir / "footnotes.jsonl", footnotes)
        write_jsonl(structured_dir / "grobid_notes.jsonl", notes)
        status.executed = True
        status.detail = (
            f"Exported TEI with {len(references)} references and {len(notes)} typed note "
            "candidates."
        )
        try:
            version_response = requests.get(config.url.rstrip("/") + "/api/version", timeout=5)
            if version_response.ok:
                status.version = version_response.text.strip()
        except requests.RequestException:
            pass
        return status, references, notes
    except (requests.RequestException, ET.ParseError) as exc:
        status.detail = f"GROBID processing failed: {exc}"
        if config.required:
            raise ProcessingError(status.detail) from exc
        return status, [], []
