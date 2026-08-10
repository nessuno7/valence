# Valence

Valence is a visual workflow engine — build typed, node-based data pipelines on a canvas and run them durably on [Temporal](https://temporal.io/).

## Demo

![The Valence graph builder: a typed pipeline of trigger, processor, merger, gate and
sink nodes wired on the canvas, with the run panel reporting a completed
workflow](docs/images/valence-image.png)

## Installation

**Prerequisites:** Docker + Docker Compose, Node 18+ (frontend), and Python 3.11 (only for running tests locally).

```bash
git clone <repo-url> && cd valence

# 1. Create your env file from the template
cp .env.example .env

# 2. Generate the REQUIRED Fernet key and paste it into .env as CREDENTIALS_ENCRYPTION_KEY
#    (the app, worker, and tests will not boot without it)
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

# 3. Build and start the backend stack (app + worker + Temporal + MinIO)
make up

# 4. Install frontend dependencies
make frontend-install
```

## Usage

Start the stack and the frontend, then build and run a pipeline from the canvas:

```bash
make up            # backend: FastAPI app, Temporal worker, Temporal server, MinIO
make frontend-dev  # Vite dev server (default http://localhost:5173), talks to the API

make open-api      # open the FastAPI Swagger docs
make open-ui       # open the Temporal Web UI
```

Open the frontend, drag nodes from the palette onto the canvas, wire them up (edges are
type-checked as you connect them), then hit **Run** to execute the pipeline. Use **Cancel**
to stop a run cleanly (tears down the whole tree, including subgraphs); **Terminate** is a
forceful last resort.

**Optional — seed demo data** (two example databases + cloud bindings, to try the DB and
file nodes):

```bash
make seed-all       # start + seed the demo Postgres/MySQL DBs and register bindings
make terminate-all  # tear it all back down
```

**Local development without Docker for the API:**

```bash
make dev          # FastAPI with hot-reload (needs Temporal running)
make venv-worker  # run the Temporal worker in a local .venv
make venv-test    # run the test suite in .venv
```

`make help` lists every available target.

## Architecture

For the design, data model, execution engine, and internals, see
[PROJECT_DESIGN.md](PROJECT_DESIGN.md).

## AI involvement

Most of `workflow_engine` (executor, builders, defs, activities, bindings, registries)
is hand-written, with a few exceptions written with [Claude Code](https://claude.com/claude-code):
the HTTP and boto3 clients, a few dev nodes (e.g. the HTTP and DB nodes — not the
`BaseNode` classes), and the sandbox code. Most API router endpoints and the DB
models/repos are hand-written, refactored with Claude Code. `core/security` and its
config are entirely Claude Code.

## Contributing

Bug reports and feature requests are welcome — please open a
[GitHub issue](../../issues). Include reproduction steps, expected vs. actual behavior,
and any relevant logs.

## License

[MIT](LICENSE).
