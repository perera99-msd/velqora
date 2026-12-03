.PHONY: help up down logs lint test validate-registry secret-scan migrate migrate-down

COMPOSE_FILE := infra/docker-compose.local.yml

help: ## Show available VELQORA developer commands
	@echo "VELQORA Sprint 0+ Developer Commands:"
	@echo "  make up                 Start local stack (Postgres, Redis, Mock Server, API, Key Broker)"
	@echo "  make down               Stop local stack and remove containers"
	@echo "  make logs               Tail logs from local stack"
	@echo "  make validate-registry  Validate registry/models.json and egress-allowlist.json schemas"
	@echo "  make lint               Run Ruff across api/, key-broker/, and mock-server/"
	@echo "  make test               Run pytest suite"
	@echo "  make secret-scan        Run gitleaks repository scan"
	@echo "  make migrate            Run Alembic upgrade head"
	@echo "  make migrate-down       Test Alembic single-step downgrade"

up: ## Start local Docker Compose stack
	docker compose -f $(COMPOSE_FILE) up -d --build

down: ## Stop local Docker Compose stack
	docker compose -f $(COMPOSE_FILE) down

logs: ## Follow local Docker Compose logs
	docker compose -f $(COMPOSE_FILE) logs -f

validate-registry: ## Validate model registry and egress allowlist against Draft 2020-12 schemas
	uv run --no-project --with jsonschema python scripts/validate_registry.py

lint: ## Run Ruff lint and format checks
	uv run --no-project --with ruff ruff check api key-broker mock-server scripts tests
	uv run --no-project --with ruff ruff format --check api key-broker mock-server scripts tests

test: ## Run automated test suite
	uv run --no-project --with pytest --with pytest-asyncio --with jsonschema pytest

secret-scan: ## Scan repository for accidental secrets using gitleaks
	gitleaks detect --source . --config .gitleaks.toml --verbose

migrate: ## Apply Alembic migrations
	cd api && alembic upgrade head

migrate-down: ## Roll back latest Alembic migration
	cd api && alembic downgrade -1
