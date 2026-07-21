.PHONY: install install-all lock-check test lint format-check typecheck compile check release-check build doctor schemas schemas-check

install:
	uv sync --locked --group dev

install-all:
	./scripts/install_full.sh --dev

lock-check:
	uv lock --check

test:
	uv run --locked pytest

lint:
	uv run --locked ruff check .

format-check:
	uv run --locked ruff format --check .

typecheck:
	uv run --locked mypy --strict src/legiverted

compile:
	uv run --locked python -m compileall -q src tests scripts

check: lock-check lint format-check typecheck test schemas-check compile

release-check: check build
	uv run --locked python scripts/check_release_artifacts.py dist

build:
	uv build

doctor:
	uv run --locked legiverted doctor

schemas:
	uv run --locked python scripts/export_schemas.py

schemas-check:
	uv run --locked python scripts/export_schemas.py --check
