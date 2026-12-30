.PHONY: check check_style fix_style test run run_in_docker portable

check: check_style test

check_style:
	uv run ruff format src/ tests/ scripts/ --check
	uv run ruff check src/ tests/ scripts/
	uv run pyright src/ tests/ scripts/

fix_style:
	uv run ruff check src/ tests/ scripts/ --fix
	uv run ruff format src/ tests/ scripts/

run:
	uv run usdb-downloader

run_in_docker:
	docker compose run --rm usdb-downloader

test:
	uv run pytest -v --tb=long

portable:
	sh scripts/build_portable.sh
