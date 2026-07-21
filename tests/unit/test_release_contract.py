from __future__ import annotations

import re
import subprocess
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def _pyproject() -> dict[str, object]:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def _locked_versions() -> dict[str, str]:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    return {str(package["name"]).casefold(): str(package["version"]) for package in lock["package"]}


def test_release_version_is_consistent_across_machine_readable_metadata() -> None:
    project = _pyproject()["project"]
    assert isinstance(project, dict)
    version = project["version"]
    assert version == "0.3.1"
    assert _locked_versions()["legiverted"] == version

    citation = yaml.safe_load((ROOT / "CITATION.cff").read_text(encoding="utf-8"))
    assert citation["version"] == version
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    release_heading = re.search(
        rf"^## \[{re.escape(str(version))}\] - (?P<date>\d{{4}}-\d{{2}}-\d{{2}})$",
        changelog,
        re.MULTILINE,
    )
    assert release_heading is not None
    assert str(citation["date-released"]) == release_heading.group("date")
    init_source = (ROOT / "src" / "legiverted" / "__init__.py").read_text(encoding="utf-8")
    assert re.search(rf'__version__\s*=\s*"{re.escape(str(version))}"', init_source)


def test_full_extra_is_locked_and_uses_the_tested_docling_api() -> None:
    project = _pyproject()["project"]
    assert isinstance(project, dict)
    extras = project["optional-dependencies"]
    assert isinstance(extras, dict)
    assert "docling==2.113.0" in extras["docling"]
    assert "docling==2.113.0" in extras["full"]
    assert "ocrmypdf>=17,<18" in extras["full"]
    assert "numpy<2.5" in extras["full"]
    locked = _locked_versions()
    assert locked["docling"] == "2.113.0"
    assert locked["ocrmypdf"].startswith("17.")
    assert tuple(int(part) for part in locked["numpy"].split(".")[:2]) < (2, 5)

    compatibility_requirements = {
        line
        for line in (ROOT / "requirements" / "docling.txt").read_text().splitlines()
        if line and not line.startswith("#")
    }
    assert compatibility_requirements == set(extras["docling"])


def test_tested_core_constraints_match_the_lockfile() -> None:
    locked = _locked_versions()
    rows = [
        line
        for line in (ROOT / "constraints" / "tested-core.txt").read_text().splitlines()
        if line and not line.startswith("#")
    ]
    assert rows
    for row in rows:
        name, expected_version = row.split("==", maxsplit=1)
        assert locked[name.casefold()] == expected_version


def test_installers_and_docker_use_the_locked_project_extras() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    shell_installer = (ROOT / "scripts" / "install_full.sh").read_text(encoding="utf-8")
    powershell_installer = (ROOT / "scripts" / "install_full.ps1").read_text(encoding="utf-8")
    combined = "\n".join((dockerfile, shell_installer, powershell_installer))
    assert "uv pip install" not in combined
    assert "requirements/docling.txt" not in combined
    assert "--locked" in dockerfile
    assert "--extra full" in dockerfile
    assert "--locked --extra full" in shell_installer
    assert '"--locked", "--extra", "full"' in powershell_installer
    assert 'ARG UV_VERSION="' not in dockerfile
    assert "ARG UV_VERSION=0.11.29" in dockerfile


def test_docker_context_excludes_private_and_workspace_only_material() -> None:
    patterns = {
        line.strip().rstrip("/")
        for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    }
    assert {
        ".git",
        ".venv",
        "algunos_archivos",
        "legiverted-output",
        "*.pdf",
        ".env",
    } <= patterns


def test_no_local_regression_inputs_or_outputs_are_tracked() -> None:
    completed = subprocess.run(
        ["git", "ls-files"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    tracked = set(completed.stdout.splitlines())
    assert not any(path.casefold().endswith(".pdf") for path in tracked)
    assert not any(path.startswith("algunos_archivos/") for path in tracked)
    assert not any(path.startswith("legiverted-output/") for path in tracked)


def test_posix_entrypoint_scripts_are_executable_in_git() -> None:
    completed = subprocess.run(
        ["git", "ls-files", "-s", "scripts/install_full.sh", "scripts/process_pdf.sh"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    rows = completed.stdout.splitlines()
    assert len(rows) == 2
    assert all(row.startswith("100755 ") for row in rows)


def test_wheel_and_sdist_configuration_package_offline_contracts() -> None:
    project = _pyproject()
    hatch = project["tool"]["hatch"]["build"]["targets"]
    assert hatch["wheel"]["force-include"]["schemas"] == "legiverted/schemas"
    sdist_includes = set(hatch["sdist"]["include"])
    assert {"/schemas", "/uv.lock", "/.dockerignore", "/Dockerfile"} <= sdist_includes


def test_package_job_waits_for_every_release_gate_and_smokes_both_path_styles() -> None:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())
    package = workflow["jobs"]["package"]
    assert set(package["needs"]) == {"core", "optional-stack", "os-smoke", "docker-core"}

    run_blocks = "\n".join(
        str(step.get("run", "")) for step in package["steps"] if isinstance(step, dict)
    )
    assert "process wheel-smoke.pdf --output-root wheel-output-relative" in run_blocks
    assert 'process "$RUNNER_TEMP/wheel-smoke.pdf"' in run_blocks
    assert '--output-root "$RUNNER_TEMP/wheel-output-absolute"' in run_blocks
