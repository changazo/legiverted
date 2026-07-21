from __future__ import annotations

import argparse
import json
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path, PurePosixPath


class ReleaseArtifactError(RuntimeError):
    """Raised when a built distribution violates the release contract."""


def _project_version(repository_root: Path) -> str:
    project = tomllib.loads((repository_root / "pyproject.toml").read_text(encoding="utf-8"))
    value = project.get("project", {}).get("version")
    if not isinstance(value, str) or not value:
        raise ReleaseArtifactError("pyproject.toml has no project.version")
    return value


def _forbidden_members(names: set[str]) -> list[str]:
    forbidden_parts = {
        ".git",
        ".venv",
        "__pycache__",
        "algunos_archivos",
        "legiverted-output",
    }
    rejected: list[str] = []
    for name in names:
        path = PurePosixPath(name)
        if path.suffix.casefold() == ".pdf" or forbidden_parts.intersection(path.parts):
            rejected.append(name)
    return sorted(rejected)


def _expected_packaged_files(repository_root: Path) -> set[str]:
    expected = {"legiverted/py.typed"}
    expected.update(
        f"legiverted/profiles/{path.name}"
        for path in (repository_root / "src" / "legiverted" / "profiles").glob("*.yaml")
    )
    expected.update(
        f"legiverted/schemas/{path.relative_to(repository_root / 'schemas').as_posix()}"
        for path in (repository_root / "schemas").rglob("*.schema.json")
    )
    return expected


def check_wheel(path: Path, repository_root: Path, version: str) -> dict[str, int | str]:
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        rejected = _forbidden_members(names)
        if rejected:
            raise ReleaseArtifactError(f"Wheel contains forbidden files: {rejected}")

        expected = _expected_packaged_files(repository_root)
        missing = sorted(expected - names)
        if missing:
            raise ReleaseArtifactError(f"Wheel is missing packaged contracts: {missing}")
        if not any(name.startswith("legiverted/schemas/v3/") for name in names):
            raise ReleaseArtifactError("Wheel has no packaged schema-3 contracts")

        metadata_names = sorted(name for name in names if name.endswith(".dist-info/METADATA"))
        if len(metadata_names) != 1:
            raise ReleaseArtifactError(
                f"Wheel must contain exactly one METADATA file, found {metadata_names}"
            )
        metadata = archive.read(metadata_names[0]).decode("utf-8")
        if f"Version: {version}\n" not in metadata:
            raise ReleaseArtifactError(f"Wheel metadata does not declare version {version}")
        for extra in ("docling", "full", "ocr"):
            if f"Provides-Extra: {extra}\n" not in metadata:
                raise ReleaseArtifactError(f"Wheel metadata is missing the {extra!r} extra")
        if "Requires-Dist: docling==2.113.0" not in metadata:
            raise ReleaseArtifactError("Wheel does not pin the tested Docling API version")

    return {"path": path.name, "member_count": len(names)}


def check_sdist(path: Path, repository_root: Path, version: str) -> dict[str, int | str]:
    with tarfile.open(path, mode="r:gz") as archive:
        names = {member.name for member in archive.getmembers() if member.isfile()}
    rejected = _forbidden_members(names)
    if rejected:
        raise ReleaseArtifactError(f"Source distribution contains forbidden files: {rejected}")

    prefix = f"legiverted-{version}/"
    required = {
        prefix + ".dockerignore",
        prefix + "Dockerfile",
        prefix + "pyproject.toml",
        prefix + "uv.lock",
    }
    required.update(
        prefix + f"schemas/{path.relative_to(repository_root / 'schemas').as_posix()}"
        for path in (repository_root / "schemas").rglob("*.schema.json")
    )
    missing = sorted(required - names)
    if missing:
        raise ReleaseArtifactError(f"Source distribution is missing release files: {missing}")
    if not any(name.startswith(prefix + "schemas/v3/") for name in names):
        raise ReleaseArtifactError("Source distribution has no schema-3 contracts")
    return {"path": path.name, "member_count": len(names)}


def check_distributions(distribution_dir: Path, repository_root: Path) -> dict[str, object]:
    if not distribution_dir.is_dir():
        raise ReleaseArtifactError(f"Distribution directory does not exist: {distribution_dir}")
    version = _project_version(repository_root)
    wheels = sorted(distribution_dir.glob(f"legiverted-{version}-*.whl"))
    sdists = sorted(distribution_dir.glob(f"legiverted-{version}.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        raise ReleaseArtifactError(
            f"Expected one wheel and one sdist for {version}; found wheels={wheels}, sdists={sdists}"
        )
    return {
        "ok": True,
        "version": version,
        "wheel": check_wheel(wheels[0], repository_root, version),
        "sdist": check_sdist(sdists[0], repository_root, version),
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Validate built Legiverted release artifacts.")
    parser.add_argument(
        "distribution_dir",
        type=Path,
        nargs="?",
        default=Path("dist"),
        help="Directory containing exactly one wheel and sdist for the current version.",
    )
    return parser


def main() -> int:
    args = _parser().parse_args()
    repository_root = Path(__file__).resolve().parents[1]
    try:
        result = check_distributions(args.distribution_dir.resolve(), repository_root)
    except (OSError, ReleaseArtifactError, tarfile.TarError, zipfile.BadZipFile) as exc:
        print(f"release artifact check failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
