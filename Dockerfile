# ──────────────────────────────────────────────
# Stage 1 – dependency builder
# ──────────────────────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /build

# Compile deps (grpcio / temporalio wheels need gcc; pyodbc needs unixODBC headers)
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc g++ libffi-dev unixodbc-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --upgrade pip \
 && pip install --no-cache-dir --prefix=/install -r requirements.txt


# ──────────────────────────────────────────────
# Stage 2 – runtime image
# ──────────────────────────────────────────────
FROM python:3.11-slim AS runtime

LABEL org.opencontainers.image.title="ai-pipeline"
LABEL org.opencontainers.image.description="FastAPI + Temporal POC — SQLite only"

# Runtime lib for pyodbc (mssql bindings). The actual ODBC *driver* (e.g.
# msodbcsql18) is deployment-specific — add it here only if you bind MSSQL.
RUN apt-get update && apt-get install -y --no-install-recommends \
    unixodbc \
    && rm -rf /var/lib/apt/lists/*

# Non-root user for security
RUN groupadd --gid 1001 appgroup \
 && useradd  --uid 1001 --gid appgroup --no-create-home appuser

WORKDIR /app

# Copy installed Python packages from builder
COPY --from=builder /install /usr/local

# Data directory for the application SQLite DB (mounted as a volume)
RUN mkdir -p /app/data && chown appuser:appgroup /app/data

# Copy application source
COPY --chown=appuser:appgroup . .

USER appuser

EXPOSE 8000

# --reload enables hot-reload when the source directory is bind-mounted.
# Shell form so uvicorn listens on the compose-provided APP_PORT (falls back to
# 8000 when run standalone). APP_HOST defaults to 0.0.0.0.
CMD uvicorn app.main:app --host "${APP_HOST:-0.0.0.0}" --port "${APP_PORT:-8000}" --reload


# ──────────────────────────────────────────────
# Stage 3 – worker : runtime + docker CLI (client only)
# ──────────────────────────────────────────────
# The Temporal worker runs node activities; code nodes shell out to
# `docker run sandbox-runner:latest ...` against the HOST daemon via the
# socket docker-compose bind-mounts in. It needs the docker *client* only
# (no daemon), and runs as root so it can reach the mounted socket.
FROM runtime AS worker

USER root

# CLI-only, arch-portable (amd64 + arm64). Pinned; bump as needed.
ARG DOCKER_CLI_VERSION=27.3.1
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
 && arch="$(dpkg --print-architecture)" \
 && case "$arch" in \
        amd64) darch=x86_64 ;; \
        arm64) darch=aarch64 ;; \
        *) echo "unsupported arch: $arch" >&2; exit 1 ;; \
    esac \
 && curl -fsSL "https://download.docker.com/linux/static/stable/${darch}/docker-${DOCKER_CLI_VERSION}.tgz" \
      | tar -xz -C /usr/local/bin --strip-components=1 docker/docker \
 && apt-get purge -y --auto-remove curl \
 && rm -rf /var/lib/apt/lists/*

# Command is supplied by docker-compose (watchfiles → run_worker).
