.PHONY: install install-all test lint typecheck check build doctor schemas schemas-check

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

check: lint typecheck test schemas-check

build:
	uv build

doctor:
	uv run legiverted doctor

schemas:
	uv run python scripts/export_schemas.py

schemas-check:
	uv run python scripts/export_schemas.py --check
