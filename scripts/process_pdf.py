from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Agent-safe Legiverted wrapper")
    parser.add_argument("input_pdf", type=Path)
    parser.add_argument("output_root", type=Path)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--profile", default="strict-citation")
    args = parser.parse_args()

    command = [
        "uv",
        "--project",
        str(args.repo.resolve()),
        "run",
        "--locked",
        "legiverted",
        "process",
        str(args.input_pdf.resolve()),
        "--output-root",
        str(args.output_root.resolve()),
        "--profile",
        args.profile,
        "--json",
    ]
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError:
        payload = {
            "ok": False,
            "exit_code": completed.returncode,
            "error": completed.stderr or completed.stdout or "No output",
        }
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
