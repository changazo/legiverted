from __future__ import annotations

from pathlib import Path


def test_bash_wrapper_resolves_paths_with_project_python() -> None:
    script = (Path(__file__).parents[2] / "scripts" / "process_pdf.sh").read_text(encoding="utf-8")

    assert 'PYTHON_RUN=("$UV_BIN" --project "$REPO_ROOT" run --locked python)' in script
    assert 'exec "$UV_BIN" --project "$REPO_ROOT" run --locked legiverted process' in script
    assert 'command -v "$PYTHON_BIN"' not in script
