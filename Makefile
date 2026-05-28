# ═══════════════════════════════════════════════════════════════════
#  AI-Pipeline — Makefile
#  Stack: FastAPI · Temporal (SQLite dev-server) · SQLAlchemy/SQLite
# ═══════════════════════════════════════════════════════════════════

# ── Config ─────────────────────────────────────────────────────────
COMPOSE        := docker compose
APP_SERVICE    := app
TEMPORAL_SVC   := temporal
PYTHON         := python3
PIP            := pip3
APP_MODULE     := app.main:app
TEMPORAL_HOST  := localhost:7233
SQLITE_DB      := data/app.db

# ── Virtualenv config ───────────────────────────────────────────────
VENV           := .venv
VENV_PYTHON    := $(VENV)/bin/python
VENV_PIP       := $(VENV)/bin/pip
VENV_PYTEST    := $(VENV)/bin/pytest
VENV_UVICORN   := $(VENV)/bin/uvicorn
VENV_STAMP     := $(VENV)/.installed   # touched after every successful install

.DEFAULT_GOAL  := help
.PHONY: help \
        build up up-d down restart ps logs logs-app logs-temporal \
        shell shell-temporal \
        install dev worker \
        db-shell db-reset \
        test test-cov lint format typecheck \
        venv venv-install venv-test venv-test-cov venv-run venv-shell venv-clean \
        clean clean-volumes prune \
        open-ui open-api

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

up:     ## Start all services in the foreground (logs visible)
	$(COMPOSE) up --build

up-d:   ## Start all services in the background (detached)
	$(COMPOSE) up --build -d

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

shell:  ## Open a bash shell inside the running app container
	$(COMPOSE) exec $(APP_SERVICE) bash

shell-temporal: ## Open a bash shell inside the Temporal container
	$(COMPOSE) exec $(TEMPORAL_SVC) bash


# ══════════════════════════════════════════════════════════════════
#  LOCAL DEVELOPMENT  (without Docker)
# ══════════════════════════════════════════════════════════════════

install: ## Install Python dependencies into the active virtualenv
	$(PIP) install --upgrade pip
	$(PIP) install -r requirements.txt

dev:    ## Run FastAPI locally with hot-reload (needs Temporal running)
	.venv/bin/uvicorn $(APP_MODULE) --host 0.0.0.0 --port 8000 --reload

worker: ## Run the Temporal worker locally (needs Temporal running)
	$(PYTHON) -m app.worker


# ══════════════════════════════════════════════════════════════════
#  TEMPORAL
# ══════════════════════════════════════════════════════════════════

open-ui: ## Open the Temporal Web UI in the default browser
	@echo "Opening Temporal UI at http://localhost:8080 ..."
	@python3 -m webbrowser http://localhost:8080 2>/dev/null || \
	  xdg-open http://localhost:8080 2>/dev/null || \
	  open     http://localhost:8080 2>/dev/null || true

open-api: ## Open the FastAPI Swagger UI in the default browser
	@echo "Opening FastAPI docs at http://localhost:8000/docs ..."
	@python3 -m webbrowser http://localhost:8000/docs 2>/dev/null || \
	  xdg-open http://localhost:8000/docs 2>/dev/null || \
	  open     http://localhost:8000/docs 2>/dev/null || true

temporal-namespace: ## Create a Temporal namespace (NAME=my-ns make temporal-namespace)
	@NAMESPACE=$${NAME:-default}; \
	  $(COMPOSE) exec $(TEMPORAL_SVC) \
	    temporal operator namespace create $$NAMESPACE \
	    --address localhost:7233 \
	  && echo "Namespace '$$NAMESPACE' ready."

temporal-workflows: ## List running Temporal workflows
	$(COMPOSE) exec $(TEMPORAL_SVC) \
	  temporal workflow list --address localhost:7233

temporal-status: ## Show Temporal cluster health
	$(COMPOSE) exec $(TEMPORAL_SVC) \
	  temporal operator cluster health --address localhost:7233


# ══════════════════════════════════════════════════════════════════
#  DATABASE  (application SQLite)
# ══════════════════════════════════════════════════════════════════

db-shell: ## Open an interactive SQLite shell on the app database
	$(COMPOSE) exec $(APP_SERVICE) \
	  python3 -c "import sqlite3, os; \
	    db=os.getenv('DATABASE_URL','').replace('sqlite+aiosqlite:///',''); \
	    print(f'Opening {db}'); import subprocess; subprocess.run(['sqlite3',db])"

db-reset: ## ⚠ Delete and recreate the application SQLite database
	@echo "WARNING: this will delete all application data."; \
	  read -p "Continue? [y/N] " ans; \
	  [ "$$ans" = "y" ] || exit 0; \
	  $(COMPOSE) exec $(APP_SERVICE) \
	    python3 -c "from app.db import reset_database; reset_database()"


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

venv-install: $(VENV_PYTHON)  ## Install all requirements into .venv
	$(VENV_PIP) install -r requirements.txt
	@echo "Dependencies installed. Activate with:  source $(VENV)/bin/activate"

venv-test: venv-install  ## Run pytest inside .venv (no Docker needed)
	$(VENV_PYTEST) tests/ -v

venv-test-cov: venv-install  ## Run pytest + coverage report inside .venv
	$(VENV_PYTEST) tests/ -v \
	  --cov=app --cov-report=term-missing --cov-report=html
	@echo "Coverage report → htmlcov/index.html"

venv-run:  ## Run a Python file inside .venv  (FILE=app/worker.py)
	@test -n "$(FILE)" || (echo "Usage: make venv-run FILE=app/worker.py" && exit 1)
	$(VENV_PYTHON) $(FILE)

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
