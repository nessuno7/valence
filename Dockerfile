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

# --reload enables hot-reload when the source directory is bind-mounted
CMD ["uvicorn", "app.main:app", \
     "--host", "0.0.0.0", \
     "--port", "8000", \
     "--reload"]
