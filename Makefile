.PHONY: verify lint format-check typecheck test contracts compose-config compose-up compose-down migrate frontend-verify

verify: lint format-check typecheck test contracts compose-config frontend-verify

lint:
	uv run ruff check .

format-check:
	uv run ruff format --check .

typecheck:
	uv run mypy src/ciq/domain src/ciq/diagnosis

test:
	uv run pytest -q

contracts:
	uv run python scripts/export_openapi.py --check

compose-config:
	docker compose config --quiet

compose-up:
	docker compose up -d

compose-down:
	docker compose down

migrate:
	uv run alembic upgrade head

frontend-verify:
	pnpm -C frontend typecheck
	pnpm -C frontend lint
	pnpm -C frontend test -- --run
	pnpm -C frontend build
