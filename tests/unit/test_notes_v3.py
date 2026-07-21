from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any

import pytest

from legiverted.extract.grobid_extractor import _parse_notes
from legiverted.models import BoundingBox, SemanticBlockRecord
from legiverted.reconcile.notes import classify_note_text, reconcile_notes


@pytest.mark.parametrize(
    ("text", "role", "note_type", "expected"),
    [
        ("University Research Center", "affiliation", "", "affiliation"),
        ("Corresponding author: person@example.test", None, "author", "correspondence"),
        ("These authors contributed equally", None, "author", "equal_contribution"),
        ("Present address", None, "author-note", "author_note"),
        ("Current address: Synthetic Institute", None, "", "author_note"),
        ("Contact: person@example.test", None, "", "correspondence"),
        ("Additional methodological detail", None, "endnote", "endnote"),
        ("1. Supporting derivation", "footnote", "", "scholarly_footnote"),
        ("Unclassified marginal note", None, "", "unknown"),
    ],
)
def test_note_classification(
    text: str,
    role: str | None,
    note_type: str,
    expected: str,
) -> None:
    assert classify_note_text(text, role=role, note_type=note_type) == expected


def test_parse_grobid_tei_notes_preserves_type_marker_coordinates_and_xml() -> None:
    root = ET.fromstring(
        """
        <TEI xmlns="http://www.tei-c.org/ns/1.0">
          <teiHeader>
            <profileDesc>
              <particDesc>
                <affiliation xml:id="aff-1" coords="1,10,20,30,40">
                  <orgName>University Research Center</orgName>
                </affiliation>
              </particDesc>
            </profileDesc>
          </teiHeader>
          <text><body>
            <note xml:id="note-1" type="footnote" place="bottom" n="1"
                  coords="2,100,200,80,20">1. Supporting derivation</note>
            <note xml:id="note-duplicate" type="footnote" place="bottom"
                  coords="2,100,200,80,20">1. Supporting derivation</note>
            <note xml:id="note-2" type="author">Corresponding author: person@example.test</note>
            <note xml:id="not-a-note" type="raw_reference">Bibliography parser scratch text</note>
          </body></text>
        </TEI>
        """
    )

    notes = _parse_notes(root)

    assert len(notes) == 3
    affiliation = notes[0]
    assert affiliation["grobid_element_id"] == "aff-1"
    assert affiliation["type"] == "affiliation"
    assert affiliation["page_number"] == 1
    assert affiliation["bbox"] == [10.0, 20.0, 40.0, 60.0]
    footnote = notes[1]
    assert footnote["grobid_element_id"] == "note-1"
    assert footnote["marker"] == "1"
    assert footnote["page_number"] == 2
    assert footnote["bbox"] == [100.0, 200.0, 180.0, 220.0]
    assert "<ns0:note" in str(footnote["tei_xml"])


def _semantic_note(
    semantic_id: str,
    *,
    page_number: int,
    role: str,
    text: str,
    y0: float,
) -> SemanticBlockRecord:
    return SemanticBlockRecord(
        semantic_block_id=semantic_id,
        page_number=page_number,
        semantic_order_index=0,
        semantic_order_source="docling",
        semantic_order_confidence=0.95,
        role=role,  # type: ignore[arg-type]
        role_confidence=0.9,
        text=text,
        evidence_block_ids=[semantic_id.replace("-S", "-B")],
        evidence_bboxes=[BoundingBox(x0=72, y0=y0, x1=528, y1=y0 + 30)],
    )


def test_reconcile_notes_anchors_native_evidence_and_retains_unresolved_grobid_notes() -> None:
    affiliation = _semantic_note(
        "P0001-S0001",
        page_number=1,
        role="affiliation",
        text="University Research Center",
        y0=100,
    )
    footnote = _semantic_note(
        "P0002-S0001",
        page_number=2,
        role="footnote",
        text="1. Supporting derivation",
        y0=700,
    )
    grobid_notes: list[dict[str, Any]] = [
        {
            "grobid_element_id": "aff-1",
            "text": "University Research Center",
            "type": "affiliation",
        },
        {
            "grobid_element_id": "note-1",
            "text": "1. Supporting derivation",
            "type": "footnote",
            "place": "bottom",
            "marker": "1",
        },
        {
            "grobid_element_id": "note-2",
            "text": "Corresponding author: person@example.test",
            "type": "author",
            "page_number": 1,
            "bbox": [80, 120, 300, 145],
        },
    ]

    notes = reconcile_notes(grobid_notes, [affiliation, footnote])

    assert [note.note_id for note in notes] == ["NOTE-00001", "NOTE-00002", "NOTE-00003"]
    reconciled = {note.grobid_element_ids[0]: note for note in notes}
    assert reconciled["aff-1"].note_class == "affiliation"
    assert reconciled["aff-1"].anchor_semantic_block_id == affiliation.semantic_block_id
    assert reconciled["aff-1"].evidence_block_ids == affiliation.evidence_block_ids
    assert reconciled["aff-1"].source == "reconciled"
    assert reconciled["note-1"].note_class == "scholarly_footnote"
    assert reconciled["note-1"].marker == "1"
    assert reconciled["note-1"].page_number == 2
    assert reconciled["note-2"].note_class == "correspondence"
    assert reconciled["note-2"].source == "grobid"
    assert reconciled["note-2"].bbox == BoundingBox(x0=80, y0=120, x1=300, y1=145)
    assert reconciled["note-2"].unresolved_reason == "no_native_note_anchor_above_threshold"


def test_reconcile_notes_anchors_multiple_fragments_to_one_combined_evidence_block() -> None:
    combined = _semantic_note(
        "P0001-S0001",
        page_number=1,
        role="affiliation",
        text=(
            "1 Synthetic Research Center, Test City. "
            "2 Deterministic Systems Institute, Example Town."
        ),
        y0=600,
    )
    first_bbox = [80, 602, 270, 612]
    second_bbox = [280, 614, 510, 624]
    raw: list[dict[str, Any]] = [
        {
            "grobid_element_id": "aff-1",
            "text": ("1 Synthetic Research Center , Test City Synthetic Research Center Test City"),
            "type": "affiliation",
            "page_number": 1,
            "bbox": first_bbox,
        },
        {
            "grobid_element_id": "aff-2",
            "text": (
                "2 Deterministic Systems Institute , Example Town "
                "Deterministic Systems Institute Example Town"
            ),
            "type": "affiliation",
            "page_number": 1,
            "bbox": second_bbox,
        },
    ]

    notes = reconcile_notes(raw, [combined])

    assert len(notes) == 2
    assert all(note.source == "reconciled" for note in notes)
    assert {note.anchor_semantic_block_id for note in notes} == {combined.semantic_block_id}
    assert {tuple(note.bbox.as_list()) for note in notes if note.bbox} == {
        tuple(first_bbox),
        tuple(second_bbox),
    }
    assert {note.marker for note in notes} == {"1", "2"}
    assert all(note.evidence_block_ids == combined.evidence_block_ids for note in notes)


def test_reconcile_notes_uses_exact_geometry_to_anchor_a_misclassified_native_block() -> None:
    block = _semantic_note(
        "P0004-S0008",
        page_number=4,
        role="body",
        text="3 Supporting deterministic implementation detail.",
        y0=700,
    )
    raw = [
        {
            "grobid_element_id": "note-3",
            "text": "Supporting deterministic implementation detail.",
            "type": "footnote",
            "place": "bottom",
            "marker": "3",
            "page_number": 4,
            "bbox": [72, 700, 400, 715],
        }
    ]

    notes = reconcile_notes(raw, [block])

    assert len(notes) == 1
    assert notes[0].source == "reconciled"
    assert notes[0].note_class == "scholarly_footnote"
    assert notes[0].anchor_semantic_block_id == block.semantic_block_id
    assert notes[0].bbox == BoundingBox(x0=72, y0=700, x1=400, y1=715)


def test_reconcile_notes_coalesces_duplicate_grobid_records_but_keeps_all_ids() -> None:
    raw: list[dict[str, Any]] = [
        {"grobid_element_id": "note-a", "text": "Long Papers)", "type": "note"},
        {"grobid_element_id": "note-b", "text": "long papers", "type": "note"},
    ]

    notes = reconcile_notes(raw, [])

    assert len(notes) == 1
    assert notes[0].source == "grobid"
    assert notes[0].grobid_element_ids == ["note-a", "note-b"]
    assert notes[0].unresolved_reason == "no_native_note_anchor_above_threshold"


def test_short_unlocated_note_is_not_associated_by_text_alone() -> None:
    affiliation = _semantic_note(
        "P0001-S0001",
        page_number=1,
        role="affiliation",
        text="Synthetic Research Center",
        y0=100,
    )

    notes = reconcile_notes(
        [{"grobid_element_id": "note-short", "text": "Research Center", "type": "note"}],
        [affiliation],
    )

    unresolved = next(note for note in notes if note.grobid_element_ids)
    assert unresolved.source == "grobid"
    assert unresolved.anchor_semantic_block_id is None
    assert unresolved.unresolved_reason == "no_native_note_anchor_above_threshold"
