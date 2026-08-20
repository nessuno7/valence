# ═══════════════════════════════════════════════════════════════════
#  Valence — Makefile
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
APP_CONTAINER  := valence-app   # container_name from docker-compose.yml
# code-execution sandbox image (built by `sandbox-build`). Keep the value flush with
# no trailing spaces: Make keeps whitespace before an inline `#`, and it's exported
# into the env docker-compose passes to the worker, so a stray space taints the image
# name and every `docker run <img>` fails with "invalid reference format".
SANDBOX_IMAGE ?= sandbox-runner:latest

# ── Test DBs (resource-binding demo) ────────────────────────────────
# Two throwaway databases in DIFFERENT dialects, each seeded with its own table
# and data, on the compose network so the worker/app reach them by hostname.
# `start-test-db` seeds both and registers each as a `db` binding — exercising the
# per-node binding chain across more than one dialect (postgresql + mysql).
TEST_DB_NETWORK      := valence_default   # fallback if the app container isn't up to sniff it

# DB 1 — Postgres, `sales` table (product, amount).
TEST_DB_NAME         := sales-db
TEST_DB_IMAGE        := postgres:16-alpine
TEST_DB_USER         := sales_user
TEST_DB_PASSWORD     := sales_pw
TEST_DB_DATABASE     := sales
TEST_DB_BINDING_NAME := Sales Prod

# DB 2 — MySQL, `inventory` table (warehouse, item, quantity). Different dialect,
# schema and data from DB 1 (mysql+pymysql; pymysql is shipped in requirements.txt).
TEST_DB2_NAME          := inventory-db
TEST_DB2_IMAGE         := mysql:8.4
TEST_DB2_USER          := inv_user
TEST_DB2_PASSWORD      := inv_pw
TEST_DB2_DATABASE      := inventory
TEST_DB2_ROOT_PASSWORD := inv_root_pw
TEST_DB2_BINDING_NAME  := Inventory Prod

# ── Virtualenv config ───────────────────────────────────────────────
VENV           := .venv
VENV_PYTHON    := $(VENV)/bin/python
VENV_PIP       := $(VENV)/bin/pip
VENV_PYTEST    := $(VENV)/bin/pytest
VENV_UVICORN   := $(VENV)/bin/uvicorn
VENV_STAMP     := $(VENV)/.installed   # touched after every successful install

.DEFAULT_GOAL  := help
.PHONY: help \
        sandbox-build build build-worker up up-d down restart ps logs logs-app logs-app-short logs-temporal logs-db \
        shell shell-temporal \
        dev \
        db-shell db-reset \
        start-test-db terminate-test-db seed-all terminate-all \
        test test-ls test-sandbox test-cov worker-stats lint format typecheck \
        venv venv-install venv-test venv-test-ls venv-test-cov venv-run venv-worker venv-shell venv-clean \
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

sandbox-build:  ## Build the code-execution sandbox image on the host daemon (run before `up`)
	docker build -f Dockerfile.sandbox -t $(SANDBOX_IMAGE) .

build: sandbox-build  ## Build (or rebuild) Docker images (incl. the sandbox image)
	$(COMPOSE) build

build-worker: sandbox-build  ## Rebuild the worker image and recreate just the worker container
	$(COMPOSE) build $(WORKER_SVC)
	$(COMPOSE) up -d --no-deps $(WORKER_SVC)

up-build: sandbox-build  ## Start all services in the foreground (logs visible)
	$(COMPOSE) up --build -d

up: sandbox-build  ## Start all services in the background (detached)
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

logs-app-short: ## Tail app logs, last 20 lines only
	$(COMPOSE) logs -f --tail=20 $(APP_SERVICE)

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
#  TEST DATABASES  (resource-binding demo — Postgres + MySQL)
# ══════════════════════════════════════════════════════════════════

start-test-db: ## Create + seed a Postgres and a MySQL demo DB, register both as bindings
	@bash scripts/start_test_db.sh

terminate-test-db: ## Remove both demo DB containers and their bindings
	@bash scripts/terminate_test_db.sh

seed-all: start-test-db ## Seed ALL test data: demo DBs + db bindings, then the non-default cloud (bucket) bindings
	@echo "→ seeding cloud-service bindings (distinct MinIO buckets)"
	@$(COMPOSE) exec -T $(APP_SERVICE) python /app/scripts/seed_cloud_services.py
	@echo "✓ all test data seeded (db bindings + cloud bindings)"

terminate-all: terminate-test-db ## Inverse of seed-all: remove demo DBs + db bindings, then the seeded cloud (bucket) bindings
	@echo "→ removing seeded cloud-service (bucket) bindings"
	@$(COMPOSE) exec -T $(APP_SERVICE) python /app/scripts/seed_cloud_services.py --teardown \
	  || echo "(app container not running — skipped cloud-binding teardown)"
	@echo "✓ all test data removed (db bindings + cloud bindings)"


# ══════════════════════════════════════════════════════════════════
#  TESTS & CODE QUALITY
# ══════════════════════════════════════════════════════════════════

# List of test files, auto-picked up from tests/test_*.py so new files just work.
TEST_FILES := $(sort $(wildcard tests/test_*.py))

# Let `test` / `venv-test` take one or more test file names (e.g. `test test_user_map_pipeline`)
# without Make treating them as unknown targets: register the extra goals as no-op rules.
ifneq (,$(filter $(firstword $(MAKECMDGOALS)),test venv-test))
  TEST_ARG := $(wordlist 2,$(words $(MAKECMDGOALS)),$(MAKECMDGOALS))
  ifneq ($(TEST_ARG),)
    $(eval $(TEST_ARG):;@:)
  endif
endif

# Canned recipe: wipe the run artefacts (graphs, schemas, contracts, nodes…) BEFORE a run,
# keeping the seeded bindings. Both test entry points start from the same clean slate, and
# whatever a run leaves behind stays inspectable until the next run.
define reset_app_db
@echo "→ resetting app DB before tests (wipes graphs, schemas, contracts… but KEEPS seeded bindings)"
@$(COMPOSE) exec -T $(APP_SERVICE) python3 -c "from app.db import reset_database; reset_database(preserve=('database_connections', 'cloud_service', 'langfuse_project'))"
endef

# Canned recipe: resolve $(TEST_ARG) into `$sel`, the list of test files to run, then hand
# it to the pytest runner passed as $(1) — used as `$(call run_selected_tests,<pytest cmd>)`.
# Two Make gotchas the body works around: a line starting with `else`/`endif` is parsed as a
# Make conditional even inside a define (so the shell `if` has no else branch), and the last
# body line must NOT end in a backslash or it swallows the `endef`.
define run_selected_tests
@files="$(TEST_FILES)"; \
args="$(strip $(TEST_ARG))"; \
sel="$$files"; \
if [ -n "$$args" ]; then \
  sel=""; \
  for a in $$args; do \
    a=$${a##*/}; a=$${a%.py}; \
    match=""; \
    for f in $$files; do \
      b=$${f##*/}; b=$${b%.py}; \
      if [ "$$b" = "$$a" ]; then match="$$f"; break; fi; \
    done; \
    [ -n "$$match" ] || { echo "No test file matches '$$a' (see: make test-ls)"; exit 1; }; \
    sel="$$sel $$match"; \
  done; \
fi; \
echo "→ running:$$sel"; \
$(1) $$sel -v
endef

test-ls: ## List the available test files (names usable with `test <name>` / `venv-test <name>`)
	@for f in $(TEST_FILES); do b=$${f##*/}; printf "  %s\n" "$${b%.py}"; done

# KEEP_TEST_ROWS=1 tells tests/conftest.py to skip its end-of-session cleanup, leaving the
# run's graphs/nodes/contracts in the DB to inspect (`make test KEEP_TEST_ROWS=1`). It has to
# be forwarded with `exec -e`: docker compose does not pass the host environment through.
test:   ## Run pytest in the app container. Args: none=all, or one or more test file names (e.g. `test test_user_map_pipeline`)
	$(reset_app_db)
	$(call run_selected_tests,$(COMPOSE) exec -T -e KEEP_TEST_ROWS=$(KEEP_TEST_ROWS) $(APP_SERVICE) pytest)

test-sandbox: ## Run the sandbox tests INSIDE the worker (only place the sandbox actually runs)
	$(COMPOSE) exec $(WORKER_SVC) pytest tests/test_sandbox.py -v

test-cov: ## Run tests and generate an HTML coverage report
	$(COMPOSE) exec $(APP_SERVICE) \
	  pytest tests/ -v --cov=app --cov-report=term-missing --cov-report=html
	@echo "Coverage report → htmlcov/index.html"

worker-stats: ## Measure a run's worker RAM + ms (graph_id=<id> for a prebuilt/test graph; omit to build a demo file pipeline). Runs on the HOST.
	@python3 scripts/measure_workflow_ram.py $(if $(graph_id),--graph-id $(graph_id))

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

venv-test-ls: test-ls ## Alias of `test-ls` — list the available test files

venv-test: venv-install ## Run pytest inside .venv. Args: none=all, or one or more test file names (e.g. `venv-test test_user_map_pipeline`)
	$(reset_app_db)
	$(call run_selected_tests,$(VENV_PYTEST))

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
