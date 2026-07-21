"""Legiverted: deterministic, page-grounded research PDF processing."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("legiverted")
except PackageNotFoundError:  # pragma: no cover - source checkout without installation
    __version__ = "0.3.1"

__all__ = ["__version__"]
