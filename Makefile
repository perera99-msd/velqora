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
	uv run --no-project --with jsonschema python -c "import json, pathlib, urllib.parse; from jsonschema import Draft202012Validator; root = pathlib.Path('registry'); models = json.loads((root / 'models.json').read_text(encoding='utf-8')); models_schema = json.loads((root / 'schema/models.schema.json').read_text(encoding='utf-8')); egress = json.loads((root / 'egress-allowlist.json').read_text(encoding='utf-8')); egress_schema = json.loads((root / 'schema/egress-allowlist.schema.json').read_text(encoding='utf-8')); Draft202012Validator(models_schema).validate(models); Draft202012Validator(egress_schema).validate(egress); allowed = {h['hostname'] for h in egress['allowed_hosts']}; [(_ for _ in ()).throw(AssertionError(f'Disallowed host for {p[\"provider_id\"]}')) for p in models['providers'] if urllib.parse.urlparse(p['base_url']).scheme != 'https' or urllib.parse.urlparse(p['base_url']).hostname not in allowed]; print('Registry and egress allowlist validated OK')"

lint: ## Run Ruff lint and format checks
	uv run --no-project --with ruff ruff check api key-broker mock-server
	uv run --no-project --with ruff ruff format --check api key-broker mock-server

test: ## Run automated test suite
	uv run --no-project --with pytest pytest tests

secret-scan: ## Scan repository for accidental secrets using gitleaks
	gitleaks detect --source . --config .gitleaks.toml --verbose

migrate: ## Apply Alembic migrations
	cd api && alembic upgrade head

migrate-down: ## Roll back latest Alembic migration
	cd api && alembic downgrade -1
