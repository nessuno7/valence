# ═══════════════════════════════════════════════════════════════════
#  AI-Pipeline — Makefile
#  Stack: FastAPI · Temporal (SQLite dev-server) · SQLAlchemy/SQLite
# ═══════════════════════════════════════════════════════════════════

-include .env
export

# ── Config ─────────────────────────────────────────────────────────
COMPOSE        := docker compose --env-file .env
APP_SERVICE    := app
TEMPORAL_SVC   := temporal
MINIO_SVC      := minio
PYTHON         := python3
APP_MODULE     := app.main:app
SQLITE_DB      := data/workflows.db
WORKER_SVC		:= worker
APP_CONTAINER  := ai-pipeline-app   # container_name from docker-compose.yml

# ── Test DB (resource-binding demo) ─────────────────────────────────
# A throwaway Postgres, seeded with a `sales` table, on the compose network so the
# worker/app reach it by hostname. `start-test-db` also registers it as a binding.
TEST_DB_NAME         := sales-db
TEST_DB_IMAGE        := postgres:16-alpine
TEST_DB_USER         := sales_user
TEST_DB_PASSWORD     := sales_pw
TEST_DB_DATABASE     := sales
TEST_DB_NETWORK      := ai-pipeline_default   # fallback if the app container isn't up to sniff it
TEST_DB_BINDING_NAME := Sales Prod

# ── Virtualenv config ───────────────────────────────────────────────
VENV           := .venv
VENV_PYTHON    := $(VENV)/bin/python
VENV_PIP       := $(VENV)/bin/pip
VENV_PYTEST    := $(VENV)/bin/pytest
VENV_UVICORN   := $(VENV)/bin/uvicorn
VENV_STAMP     := $(VENV)/.installed   # touched after every successful install

.DEFAULT_GOAL  := help
.PHONY: help \
        build build-worker up up-d down restart ps logs logs-app logs-temporal logs-db \
        shell shell-temporal \
        dev \
        db-shell db-reset \
        start-test-db terminate-test-db \
        test test-cov lint format typecheck \
        venv venv-install venv-test venv-test-cov venv-run venv-worker venv-shell venv-clean \
        clean clean-volumes prune \
        open-ui open-api \
        frontend-dev frontend-install frontend-build frontend-typecheck frontend-up frontend-down \
        frontend-logs frontend-shell open-frontend

# ── Help ────────────────────────────────────────────────────────────
help:   ## Show this help message
	@grep -E '^[a-zA-Z_-]+:.*##' $(MAKEFILE_LIST) \
	  | awk 'BEGIN {FS = ":.*##"}; {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}' \
	  | sort


# ══════════════════════════════════════════════════════════════════
#  DOCKER / COMPOSE
# ══════════════════════════════════════════════════════════════════

build:  ## Build (or rebuild) Docker images
	$(COMPOSE) build

build-worker:  ## Rebuild the worker image and recreate just the worker container
	$(COMPOSE) build $(WORKER_SVC)
	$(COMPOSE) up -d --no-deps $(WORKER_SVC)

up-build:     ## Start all services in the foreground (logs visible)
	$(COMPOSE) up --build -d

up:   ## Start all services in the background (detached)
	$(COMPOSE) up -d

up-temporal: ## just start temporal service
	$(COMPOSE) up -d temporal

down:   ## Stop and remove containers (keeps volumes)
	$(COMPOSE) down

restart: ## Restart all services
	$(COMPOSE) restart

ps:     ## Show status of running containers
	$(COMPOSE) ps

logs:   ## Tail logs from ALL services
	$(COMPOSE) logs -f

logs-app: ## Tail logs from the FastAPI app only
	$(COMPOSE) logs -f $(APP_SERVICE)

logs-temporal: ## Tail logs from the Temporal dev-server only
	$(COMPOSE) logs -f $(TEMPORAL_SVC)

logs-db: ## Tail logs from the MinIO object store
	$(COMPOSE) logs -f $(MINIO_SVC)

logs-wk:
	$(COMPOSE) logs -f $(WORKER_SVC)

shell:  ## Open a bash shell inside the running app container
	$(COMPOSE) exec $(APP_SERVICE) bash

shell-temporal: ## Open a bash shell inside the Temporal container
	$(COMPOSE) exec $(TEMPORAL_SVC) bash


# ══════════════════════════════════════════════════════════════════
#  LOCAL DEVELOPMENT  (without Docker)
# ══════════════════════════════════════════════════════════════════

dev:    ## Run FastAPI locally with hot-reload (needs Temporal running)
	.venv/bin/uvicorn $(APP_MODULE) --host 0.0.0.0 --port $(APP_PORT) --reload


# ══════════════════════════════════════════════════════════════════
#  TEMPORAL
# ══════════════════════════════════════════════════════════════════

open-ui: ## Open the Temporal Web UI in the default browser
	@echo "Opening Temporal UI at http://localhost:$(TEMPORAL_UI_PORT) ..."
	@python3 -m webbrowser http://localhost:$(TEMPORAL_UI_PORT) 2>/dev/null || \
	  xdg-open http://localhost:$(TEMPORAL_UI_PORT) 2>/dev/null || \
	  open     http://localhost:$(TEMPORAL_UI_PORT) 2>/dev/null || true

open-api: ## Open the FastAPI Swagger UI in the default browser
	@echo "Opening FastAPI docs at http://localhost:$(APP_PORT)/docs ..."
	@python3 -m webbrowser http://localhost:$(APP_PORT)/docs 2>/dev/null || \
	  xdg-open http://localhost:$(APP_PORT)/docs 2>/dev/null || \
	  open     http://localhost:$(APP_PORT)/docs 2>/dev/null || true

temporal-namespace: ## Create a Temporal namespace (NAME=my-ns make temporal-namespace)
	@NAMESPACE=$${NAME:-default}; \
	  $(COMPOSE) exec $(TEMPORAL_SVC) \
	    temporal operator namespace create $$NAMESPACE \
	    --address localhost:$(TEMPORAL_PORT) \
	  && echo "Namespace '$$NAMESPACE' ready."

temporal-workflows: ## List running Temporal workflows
	$(COMPOSE) exec $(TEMPORAL_SVC) \
	  temporal workflow list --address localhost:$(TEMPORAL_PORT)

temporal-status: ## Show Temporal cluster health
	$(COMPOSE) exec $(TEMPORAL_SVC) \
	  temporal operator cluster health --address localhost:$(TEMPORAL_PORT)


# ══════════════════════════════════════════════════════════════════
#  DATABASE  (application SQLite)
# ══════════════════════════════════════════════════════════════════

db-shell: ## Open an interactive SQLite shell on the app database
	$(COMPOSE) exec -it $(APP_SERVICE) python3 -c "\
import sqlite3, os, re; \
url = os.getenv('DATABASE_URL',''); \
db = re.sub(r'^sqlite:////', '/', re.sub(r'^sqlite:///./', '', url)); \
print(f'Connected to {db}'); \
con = sqlite3.connect(db); \
con.isolation_level = None; \
import code; code.interact(local={'db': con, 'sql': lambda q: [print(r) for r in con.execute(q)]})"

# for use there are buil in commands like  sql("SELECT * FROM graph_definitions;") or db.close()

db-reset: ## ⚠ Delete and recreate the application SQLite database
	@echo "WARNING: this will delete all application data."; \
	  read -p "Continue? [y/N] " ans; \
	  [ "$$ans" = "y" ] || exit 0; \
	  $(COMPOSE) exec $(APP_SERVICE) \
	    python3 -c "from app.db import reset_database; reset_database()"


# ══════════════════════════════════════════════════════════════════
#  TEST DATABASE  (resource-binding demo)
# ══════════════════════════════════════════════════════════════════

start-test-db: ## Create + seed the demo Postgres DB and register it as a binding
	@docker rm -f $(TEST_DB_NAME) >/dev/null 2>&1 || true
	@NET=$$(docker inspect $(APP_CONTAINER) --format '{{range $$k,$$v := .NetworkSettings.Networks}}{{$$k}}{{end}}' 2>/dev/null); \
	  [ -n "$$NET" ] || NET=$(TEST_DB_NETWORK); \
	  echo "→ creating $(TEST_DB_NAME) on network $$NET"; \
	  docker run -d --name $(TEST_DB_NAME) --network $$NET \
	    -e POSTGRES_DB=$(TEST_DB_DATABASE) -e POSTGRES_USER=$(TEST_DB_USER) -e POSTGRES_PASSWORD=$(TEST_DB_PASSWORD) \
	    $(TEST_DB_IMAGE) >/dev/null
	@echo "→ waiting for Postgres"
	@for i in $$(seq 1 30); do docker exec $(TEST_DB_NAME) pg_isready -U $(TEST_DB_USER) -d $(TEST_DB_DATABASE) >/dev/null 2>&1 && break; sleep 1; done
	@echo "→ seeding sales table"
	@docker exec $(TEST_DB_NAME) psql -U $(TEST_DB_USER) -d $(TEST_DB_DATABASE) -v ON_ERROR_STOP=1 \
	  -c "CREATE TABLE IF NOT EXISTS sales (id SERIAL PRIMARY KEY, product TEXT NOT NULL, amount NUMERIC NOT NULL); INSERT INTO sales (product, amount) VALUES ('widget',19.99),('gadget',49.50),('gizmo',12.00),('sprocket',7.25);" >/dev/null
	@curl -sf http://localhost:$(APP_PORT)/health >/dev/null 2>&1 || { echo "✗ app not running — run 'make up' first"; exit 1; }
	@echo "→ registering binding '$(TEST_DB_BINDING_NAME)'"
	@for id in $$(curl -s http://localhost:$(APP_PORT)/db-connections | $(PYTHON) -c "import sys,json;[print(c['id']) for c in json.load(sys.stdin) if c['name']=='$(TEST_DB_BINDING_NAME)']" 2>/dev/null); do \
	    curl -s -X DELETE http://localhost:$(APP_PORT)/db-connections/$$id >/dev/null; done
	@resp=$$(curl -s -X POST http://localhost:$(APP_PORT)/db-connections -H 'Content-Type: application/json' \
	    -d '{"name":"$(TEST_DB_BINDING_NAME)","dialect":"postgresql","host":"$(TEST_DB_NAME)","port":5432,"database":"$(TEST_DB_DATABASE)","username":"$(TEST_DB_USER)","password":"$(TEST_DB_PASSWORD)"}'); \
	  echo "$$resp" | grep -q '"id"' \
	    && echo "✓ test DB ready — binding '$(TEST_DB_BINDING_NAME)' → host '$(TEST_DB_NAME)'" \
	    || { echo "✗ binding creation failed: $$resp"; echo "  (is CREDENTIALS_ENCRYPTION_KEY a valid Fernet key in .env?)"; exit 1; }

terminate-test-db: ## Remove the demo Postgres DB container and its binding
	@curl -sf http://localhost:$(APP_PORT)/health >/dev/null 2>&1 && \
	  for id in $$(curl -s http://localhost:$(APP_PORT)/db-connections | $(PYTHON) -c "import sys,json;[print(c['id']) for c in json.load(sys.stdin) if c['name']=='$(TEST_DB_BINDING_NAME)']" 2>/dev/null); do \
	    curl -s -X DELETE http://localhost:$(APP_PORT)/db-connections/$$id >/dev/null && echo "✓ binding '$(TEST_DB_BINDING_NAME)' removed"; done || true
	@docker rm -f $(TEST_DB_NAME) >/dev/null 2>&1 && echo "✓ $(TEST_DB_NAME) removed" || echo "(no $(TEST_DB_NAME) container)"


# ══════════════════════════════════════════════════════════════════
#  TESTS & CODE QUALITY
# ══════════════════════════════════════════════════════════════════

test:   ## Run the test suite with pytest
	$(COMPOSE) exec $(APP_SERVICE) pytest tests/ -v

test-cov: ## Run tests and generate an HTML coverage report
	$(COMPOSE) exec $(APP_SERVICE) \
	  pytest tests/ -v --cov=app --cov-report=term-missing --cov-report=html
	@echo "Coverage report → htmlcov/index.html"

lint:   ## Lint with ruff (fast Python linter)
	$(COMPOSE) exec $(APP_SERVICE) ruff check app/ tests/

format: ## Auto-format code with ruff
	$(COMPOSE) exec $(APP_SERVICE) ruff format app/ tests/

typecheck: ## Static type-check with mypy
	$(COMPOSE) exec $(APP_SERVICE) mypy app/


# ══════════════════════════════════════════════════════════════════
#  LOCAL VIRTUALENV  (no Docker — pure Python testing)
# ══════════════════════════════════════════════════════════════════

# Internal: create .venv only if it does not already exist
$(VENV_PYTHON):
	$(PYTHON) -m venv $(VENV)
	$(VENV_PIP) install --upgrade pip

venv: $(VENV_PYTHON)  ## Create the local .venv virtualenv (idempotent)
	@echo "Virtualenv ready → $(VENV)/"

venv-upgrade:
	$(VENV_PIP) install --upgrade pip

venv-install: $(VENV_PYTHON)  ## Install all requirements into .venv
	$(VENV_PIP) install -r requirements.txt
	@echo "Dependencies installed. Activate with:  source $(VENV)/bin/activate"

venv-test: ## Run pytest inside .venv (no Docker needed)
	$(VENV_PYTEST) tests/ -v

venv-test-cov: venv-install  ## Run pytest + coverage report inside .venv
	$(VENV_PYTEST) tests/ -v \
	  --cov=app --cov-report=term-missing --cov-report=html
	@echo "Coverage report → htmlcov/index.html"

venv-run:  ## Run a module inside app, example usage: make venv-run FILE=workflow_engine/worker/run_worker.py
	@test -n "$(FILE)" || (echo "Usage: make venv-run FILE=workflow_engine/worker/run_worker.py" && exit 1)
	$(VENV_PYTHON) -m app.$(subst /,.,$(FILE:.py=))

venv-worker: ## Run the Temporal worker inside .venv (shortcut for venv-run on run_worker.py)
	$(MAKE) venv-run FILE=workflow_engine/worker/run_worker.py

venv-shell: $(VENV_PYTHON)  ## Open an interactive Python REPL inside .venv
	$(VENV_PYTHON)

venv-clean:  ## Remove the .venv directory entirely
	rm -rf $(VENV)
	@echo ".venv removed."


# ══════════════════════════════════════════════════════════════════
#  CLEANUP
# ══════════════════════════════════════════════════════════════════

clean:  ## Remove Python bytecode, cache files, and coverage artefacts
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -name "*.pyc" -o -name "*.pyo" | xargs rm -f 2>/dev/null || true
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov .coverage
	@echo "Tip: run 'make venv-clean' to also remove .venv"

clean-volumes: ## ⚠ Remove Docker volumes (deletes ALL persisted data)
	@echo "WARNING: this will erase Temporal and application databases."; \
	  read -p "Continue? [y/N] " ans; \
	  [ "$$ans" = "y" ] || exit 0; \
	  $(COMPOSE) down -v

prune:  ## ⚠ Docker system prune — removes unused images, networks, caches
	docker system prune -f


# ══════════════════════════════════════════════════════════════════
#  FRONTEND  (Vite + React + TypeScript)
# ══════════════════════════════════════════════════════════════════

FRONTEND_DIR     := frontend
FRONTEND_SERVICE := frontend

frontend-install: ## Install frontend npm dependencies on the host
	cd $(FRONTEND_DIR) && npm install

frontend-dev: ## Run the Vite dev server on the HOST (talks to dockerized API)
	cd $(FRONTEND_DIR) && VITE_API_URL=http://localhost:$(APP_PORT) npm run dev

frontend-build: ## Build the frontend for production
	cd $(FRONTEND_DIR) && npm run build

frontend-typecheck: ## Type-check the frontend (tsc) inside the container — needs `make frontend-up`
	$(COMPOSE) exec $(FRONTEND_SERVICE) npx tsc -b

frontend-up: ## Start the frontend container (dockerized Vite dev server)
	$(COMPOSE) up -d $(FRONTEND_SERVICE)

frontend-down: ## Stop the frontend container only
	$(COMPOSE) stop $(FRONTEND_SERVICE)

frontend-logs: ## Tail logs from the frontend container
	$(COMPOSE) logs -f $(FRONTEND_SERVICE)

frontend-shell: ## Open a shell inside the frontend container
	$(COMPOSE) exec $(FRONTEND_SERVICE) sh

open-frontend: ## Open the frontend in the default browser
	@echo "Opening frontend at http://localhost:5173 ..."
	@python3 -m webbrowser http://localhost:5173 2>/dev/null || \
	  xdg-open http://localhost:5173 2>/dev/null || \
	  open     http://localhost:5173 2>/dev/null || true
