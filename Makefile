.PHONY: check check_style fix_style test run run_in_docker portable

check: check_style test

check_style:
	uv run --locked ruff format --check src tests scripts
	uv run --locked ruff check src tests scripts
	uv run --locked pyright src tests scripts

fix_style:
	uv run --locked ruff check --fix src tests scripts
	uv run --locked ruff format src tests scripts

run:
	uv run --locked usdb-downloader

run_in_docker:
	docker compose run --rm usdb-downloader

test:
	uv run --locked pytest -v --tb=long

portable:
	sh scripts/build_portable.sh
