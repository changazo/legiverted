from __future__ import annotations

import json

from legiverted.cli import _emit_result
from legiverted.models import ProcessResult
from legiverted.utils import json_stdout


def test_human_output_describes_degraded_success_without_saying_failed(capsys) -> None:
    result = ProcessResult(
        ok=False,
        document_id="fixture",
        output_dir="out/fixture",
        primary_corpus="out/fixture/corpus/semantic_page_bounded.txt",
        warning_count=2,
        structurally_valid=True,
        extraction_complete=False,
        semantic_order_reliable=True,
        citation_ready=False,
        exit_code=0,
    )

    _emit_result(result, machine_json=False)

    captured = capsys.readouterr()
    assert "Processed with degraded quality" in captured.err
    assert "Failed" not in captured.err
    assert "citation_ready=False" in captured.err


def test_machine_json_is_console_encoding_safe_and_round_trips_unicode() -> None:
    payload = {"symbol": "\u2217", "label": "caf\u00e9"}

    encoded = json_stdout(payload)

    assert encoded.isascii()
    assert json.loads(encoded) == payload
