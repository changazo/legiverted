.PHONY: install install-all test lint typecheck check build doctor schemas

install:
	uv sync --group dev

install-all:
	./scripts/install_full.sh --dev

test:
	uv run pytest

lint:
	uv run ruff check .

typecheck:
	uv run mypy src/legiverted

check: lint typecheck test

build:
	uv build

doctor:
	uv run legiverted doctor

schemas:
	PYTHONPATH=src python scripts/export_schemas.py
