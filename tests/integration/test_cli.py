from __future__ import annotations

import json
from pathlib import Path

import pymupdf
from typer.testing import CliRunner

from legiverted.cli import app

runner = CliRunner()


def test_cli_json_contract(tmp_path: Path) -> None:
    pdf = tmp_path / "one.pdf"
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "One page paper")
    document.save(pdf)
    document.close()

    result = runner.invoke(
        app,
        [
            "process",
            str(pdf),
            "--output-root",
            str(tmp_path / "out"),
            "--profile",
            "fast",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["ok"] is True
    assert payload["page_count"] == 1
    assert Path(payload["manifest"]).exists()
