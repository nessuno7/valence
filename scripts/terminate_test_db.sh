#!/usr/bin/env bash
# Remove both demo DB containers and their `db` bindings. Ported verbatim from the
# Makefile `terminate-test-db` target. Config comes from the environment with
# defaults so the script also runs standalone.
set -e

# Only plain KEY=value lines — skip Make-style `KEY = value` and comments.
if [ -f .env ]; then set -a; . <(grep -E '^[A-Za-z_][A-Za-z0-9_]*=' .env); set +a; fi

APP_PORT="${APP_PORT:-8000}"
PYTHON="${PYTHON:-python3}"
TEST_DB_NAME="${TEST_DB_NAME:-sales-db}"
TEST_DB2_NAME="${TEST_DB2_NAME:-inventory-db}"
TEST_DB_BINDING_NAME="${TEST_DB_BINDING_NAME:-Sales Prod}"
TEST_DB2_BINDING_NAME="${TEST_DB2_BINDING_NAME:-Inventory Prod}"

if curl -sf "http://localhost:$APP_PORT/health" >/dev/null 2>&1; then
  for name in "$TEST_DB_BINDING_NAME" "$TEST_DB2_BINDING_NAME"; do
    for id in $(curl -s "http://localhost:$APP_PORT/resources/db-connections" | "$PYTHON" -c "import sys,json;[print(c['id']) for c in json.load(sys.stdin) if c['name']=='$name']" 2>/dev/null); do
      curl -s -X DELETE "http://localhost:$APP_PORT/resources/db-connections/$id" >/dev/null && echo "✓ binding '$name' removed"; done; done
fi
for c in "$TEST_DB_NAME" "$TEST_DB2_NAME"; do
  docker rm -f "$c" >/dev/null 2>&1 && echo "✓ $c removed" || echo "(no $c container)"
done
