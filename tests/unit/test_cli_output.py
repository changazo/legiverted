from __future__ import annotations

from legiverted.cli import _emit_result
from legiverted.models import ProcessResult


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
