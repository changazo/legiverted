from __future__ import annotations

import importlib.metadata
import importlib.util
import shutil
import sys
from pathlib import Path
from typing import Annotated, Any, NoReturn

import requests
import typer
from rich.console import Console
from rich.table import Table

from legiverted import __version__
from legiverted.config import PROFILE_NAMES
from legiverted.diagnostics import inspect_existing_qa, inspect_output_page
from legiverted.exceptions import InputError, LegivertedError
from legiverted.models import ProcessResult
from legiverted.pipeline import process_pdf
from legiverted.utils import json_stdout

app = typer.Typer(
    name="legiverted",
    help="Create deterministic, page-grounded research-PDF corpora for humans and AI agents.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console(stderr=True)

EXIT_OK = 0
EXIT_INPUT = 2
EXIT_DEPENDENCY = 3
EXIT_PROCESSING = 4
EXIT_QA = 5
EXIT_INTERNAL = 10


def _emit_result(result: ProcessResult, machine_json: bool) -> None:
    if machine_json:
        typer.echo(json_stdout(result.model_dump(mode="json")))
        return
    if result.ok:
        console.print(f"[bold green]Processed[/bold green] {result.document_id}")
        console.print(f"Output: {result.output_dir}")
        console.print(f"Primary corpus: {result.primary_corpus}")
        if result.warning_count:
            console.print(f"Warnings: {result.warning_count}")
    elif result.error is None and result.output_dir is not None:
        console.print(
            f"[bold yellow]Processed with degraded quality[/bold yellow] {result.document_id}"
        )
        console.print(f"Output: {result.output_dir}")
        console.print(f"Primary corpus: {result.primary_corpus}")
        console.print(
            "Quality: "
            f"structural={result.structurally_valid}, "
            f"complete={result.extraction_complete}, "
            f"semantic_order={result.semantic_order_reliable}, "
            f"citation_ready={result.citation_ready}"
        )
        console.print(f"Warnings: {result.warning_count}")
    else:
        console.print(f"[bold red]Failed:[/bold red] {result.error}")


def _emit_diagnostic(payload: dict[str, Any], machine_json: bool) -> None:
    if machine_json:
        typer.echo(json_stdout(payload))
        return
    if payload.get("ok"):
        command = str(payload.get("command", "diagnostic"))
        console.print(f"[bold green]{command}[/bold green] {payload.get('document_id') or '-'}")
        if payload.get("page_number") is not None:
            console.print(f"Physical page: {payload['page_number']} of {payload.get('page_count')}")
        if command == "qa":
            console.print(
                f"Issues: {payload.get('error_count', 0)} errors, "
                f"{payload.get('warning_count', 0)} warnings"
            )
        else:
            console.print(
                f"Semantic blocks: {len(payload.get('semantic_blocks', []))}; "
                f"chunks: {len(payload.get('chunks', []))}; "
                f"QA issues: {len(payload.get('qa_issues', []))}"
            )
        return
    console.print(f"[bold red]Failed:[/bold red] {payload.get('error')}")


def _raise_diagnostic_error(exc: Exception, machine_json: bool) -> NoReturn:
    if isinstance(exc, InputError):
        code = EXIT_INPUT
    elif isinstance(exc, LegivertedError):
        name = exc.__class__.__name__
        code = EXIT_QA if name == "QAError" else EXIT_PROCESSING
        if name == "DependencyUnavailableError":
            code = EXIT_DEPENDENCY
    else:
        code = EXIT_INTERNAL
    message = str(exc)
    if code == EXIT_INTERNAL:
        message = f"Unexpected internal error: {message}"
    _emit_diagnostic({"ok": False, "exit_code": code, "error": message}, machine_json)
    raise typer.Exit(code) from exc


@app.command()
def process(
    input_pdf: Annotated[
        Path,
        typer.Argument(
            help="Path to a PDF. Absolute paths are recommended for agent-driven execution.",
        ),
    ],
    output_root: Annotated[
        Path,
        typer.Option(
            "--output-root",
            "-o",
            help="Directory under which Legiverted creates a deterministic document folder.",
        ),
    ] = Path("legiverted-output"),
    profile: Annotated[
        str,
        typer.Option(
            "--profile",
            "-p",
            help=f"Processing profile: {', '.join(PROFILE_NAMES)}.",
        ),
    ] = "standard",
    config: Annotated[
        Path | None,
        typer.Option("--config", help="Optional YAML file merged over the selected profile."),
    ] = None,
    document_id: Annotated[
        str | None,
        typer.Option("--document-id", help="Override the stable output document ID."),
    ] = None,
    overwrite: Annotated[
        bool,
        typer.Option("--overwrite", help="Replace an existing non-empty output directory."),
    ] = False,
    machine_json: Annotated[
        bool,
        typer.Option("--json", help="Write exactly one machine-readable JSON object to stdout."),
    ] = False,
    no_ocr: Annotated[
        bool,
        typer.Option("--no-ocr", help="Disable OCR even when the selected profile enables it."),
    ] = False,
    no_docling: Annotated[
        bool,
        typer.Option("--no-docling", help="Disable Docling structural extraction."),
    ] = False,
    no_grobid: Annotated[
        bool,
        typer.Option("--no-grobid", help="Disable GROBID academic extraction."),
    ] = False,
    grobid_url: Annotated[
        str | None,
        typer.Option("--grobid-url", help="Override the local GROBID service URL."),
    ] = None,
) -> None:
    """Process one PDF into a page-grounded output directory."""
    try:
        result = process_pdf(
            input_pdf,
            output_root=output_root,
            profile=profile,
            config_path=config,
            document_id=document_id,
            overwrite=overwrite,
            command=["legiverted", *sys.argv[1:]],
            disable_ocr=no_ocr,
            disable_docling=no_docling,
            disable_grobid=no_grobid,
            grobid_url=grobid_url,
        )
        _emit_result(result, machine_json)
    except InputError as exc:
        result = ProcessResult(ok=False, error=str(exc), exit_code=EXIT_INPUT)
        _emit_result(result, machine_json)
        raise typer.Exit(EXIT_INPUT) from exc
    except LegivertedError as exc:
        name = exc.__class__.__name__
        code = EXIT_QA if name == "QAError" else EXIT_PROCESSING
        if name == "DependencyUnavailableError":
            code = EXIT_DEPENDENCY
        result = ProcessResult(ok=False, error=str(exc), exit_code=code)
        _emit_result(result, machine_json)
        raise typer.Exit(code) from exc
    except Exception as exc:  # unexpected bug; preserve a stable machine contract
        result = ProcessResult(
            ok=False,
            error=f"Unexpected internal error: {exc}",
            exit_code=EXIT_INTERNAL,
        )
        _emit_result(result, machine_json)
        raise typer.Exit(EXIT_INTERNAL) from exc


@app.command("inspect-page")
def inspect_page(
    output_dir: Annotated[
        Path,
        typer.Argument(help="Path to an existing Legiverted document output directory."),
    ],
    page: Annotated[
        int,
        typer.Argument(help="One-based physical PDF page number to inspect."),
    ],
    machine_json: Annotated[
        bool,
        typer.Option("--json", help="Write exactly one machine-readable JSON object to stdout."),
    ] = False,
) -> None:
    """Read the evidence, semantics, retrieval records, and QA for one page."""
    try:
        payload = inspect_output_page(output_dir, page)
        _emit_diagnostic(payload, machine_json)
    except Exception as exc:
        _raise_diagnostic_error(exc, machine_json)


@app.command("qa")
def qa(
    output_dir: Annotated[
        Path,
        typer.Argument(help="Path to an existing Legiverted document output directory."),
    ],
    machine_json: Annotated[
        bool,
        typer.Option("--json", help="Write exactly one machine-readable JSON object to stdout."),
    ] = False,
    page: Annotated[
        int | None,
        typer.Option("--page", help="Filter issues to one physical PDF page."),
    ] = None,
) -> None:
    """Read an existing QA report, optionally filtered to one physical page."""
    try:
        payload = inspect_existing_qa(output_dir, page)
        _emit_diagnostic(payload, machine_json)
    except Exception as exc:
        _raise_diagnostic_error(exc, machine_json)


@app.command()
def doctor(
    machine_json: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable dependency diagnostics."),
    ] = False,
    grobid_url: Annotated[
        str,
        typer.Option("--grobid-url", help="GROBID URL to probe."),
    ] = "http://localhost:8070",
) -> None:
    """Report Python packages, system executables, and local service availability."""
    packages = ["PyMuPDF", "pypdf", "pydantic", "typer", "docling", "ocrmypdf"]
    package_rows = []
    for package in packages:
        module_name = "pymupdf" if package == "PyMuPDF" else package
        available = importlib.util.find_spec(module_name) is not None
        try:
            version = importlib.metadata.version(package) if available else None
        except importlib.metadata.PackageNotFoundError:
            version = None
        package_rows.append({"name": package, "available": available, "version": version})

    executables = ["tesseract", "gs", "qpdf", "docker"]
    executable_rows = [
        {"name": executable, "available": shutil.which(executable) is not None}
        for executable in executables
    ]

    grobid = {"url": grobid_url, "available": False, "detail": None}
    try:
        response = requests.get(grobid_url.rstrip("/") + "/api/isalive", timeout=3)
        response.raise_for_status()
        grobid["available"] = True
        grobid["detail"] = response.text.strip()
    except requests.RequestException as exc:
        grobid["detail"] = str(exc)

    payload = {
        "legiverted_version": __version__,
        "python": sys.version.split()[0],
        "packages": package_rows,
        "executables": executable_rows,
        "grobid": grobid,
    }
    if machine_json:
        typer.echo(json_stdout(payload))
        return

    console.print(f"Legiverted {__version__} on Python {payload['python']}")
    table = Table(title="Python packages")
    table.add_column("Package")
    table.add_column("Available")
    table.add_column("Version")
    for row in package_rows:
        table.add_row(
            str(row["name"]), "yes" if bool(row["available"]) else "no", str(row["version"] or "-")
        )
    console.print(table)

    system_table = Table(title="System executables")
    system_table.add_column("Executable")
    system_table.add_column("Available")
    for row in executable_rows:
        system_table.add_row(str(row["name"]), "yes" if bool(row["available"]) else "no")
    console.print(system_table)
    console.print(
        f"GROBID at {grobid_url}: {'available' if grobid['available'] else 'unavailable'}"
    )


@app.command()
def version() -> None:
    """Print the Legiverted version."""
    typer.echo(__version__)
