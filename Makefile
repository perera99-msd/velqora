.PHONY: help up down logs lint test validate-registry ci-local secret-scan migrate migrate-down

COMPOSE_FILE := infra/docker-compose.local.yml

help: ## Show available VELQORA developer commands
	@echo "VELQORA Sprint 0+ Developer Commands:"
	@echo "  make up                 Start local stack (Postgres, Redis, Mock Server, API, Key Broker)"
	@echo "  make down               Stop local stack and remove containers"
	@echo "  make logs               Tail logs from local stack"
	@echo "  make validate-registry  Validate registry/models.json and egress-allowlist.json schemas"
	@echo "  make lint               Run Ruff across api/, key-broker/, mock-server/, scripts/, and tests/"
	@echo "  make test               Run pytest suite"
	@echo "  make ci-local           Run the full local CI verification suite (registry, OpenAPI, Ruff, pytest, web typecheck)"
	@echo "  make secret-scan        Run gitleaks repository scan"
	@echo "  make migrate            Run Alembic upgrade head"
	@echo "  make migrate-down       Test Alembic single-step downgrade"

up: ## Start local Docker Compose stack and wait for healthy services
	docker compose -f $(COMPOSE_FILE) up -d --build --wait

down: ## Stop local Docker Compose stack
	docker compose -f $(COMPOSE_FILE) down

logs: ## Follow local Docker Compose logs
	docker compose -f $(COMPOSE_FILE) logs -f

validate-registry: ## Validate model registry and egress allowlist against Draft 2020-12 schemas
	uv run --no-project --with-requirements requirements-ci.txt python scripts/validate_registry.py

lint: ## Run Ruff lint and format checks
	uv run --no-project --with-requirements requirements-ci.txt ruff check api key-broker mock-server scripts tests
	uv run --no-project --with-requirements requirements-ci.txt ruff format --check api key-broker mock-server scripts tests

test: ## Run automated test suite
	uv run --no-project --with-requirements requirements-ci.txt pytest

ci-local: ## Run the exact local CI verification commands (mirrors .github/workflows/ci.yml)
	uv run --no-project --with-requirements requirements-ci.txt python scripts/validate_registry.py
	uv run --no-project --with-requirements requirements-ci.txt python -c "import yaml; from openapi_spec_validator import validate; validate(yaml.safe_load(open('docs/openapi/v1.yaml', encoding='utf-8'))); print('OpenAPI 3.1 valid')"
	uv run --no-project --with-requirements requirements-ci.txt ruff check api key-broker mock-server scripts tests
	uv run --no-project --with-requirements requirements-ci.txt ruff format --check api key-broker mock-server scripts tests
	uv run --no-project --with-requirements requirements-ci.txt pytest -v tests/security/test_secret_leak.py
	uv run --no-project --with-requirements requirements-ci.txt pytest
	cd web && npm run typecheck && npm test && npm run build

secret-scan: ## Scan repository for accidental secrets using gitleaks
	gitleaks detect --source . --config .gitleaks.toml --verbose

migrate: ## Apply Alembic migrations
	cd api && alembic upgrade head

migrate-down: ## Roll back latest Alembic migration
	cd api && alembic downgrade -1
