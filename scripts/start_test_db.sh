#!/usr/bin/env bash
# Create + seed a Postgres and a MySQL demo DB on the compose network, then
# register each as a `db` binding via the running app's API. Ported verbatim from
# the Makefile `start-test-db` target. Config comes from the environment (the
# Makefile exports its vars) with defaults so the script also runs standalone.
set -e

# Load .env for standalone runs (harmless when `make` already exported these).
# Only plain KEY=value lines — skip Make-style `KEY = value` and comments, which
# bash can't source.
if [ -f .env ]; then set -a; . <(grep -E '^[A-Za-z_][A-Za-z0-9_]*=' .env); set +a; fi

APP_CONTAINER="${APP_CONTAINER:-ai-pipeline-app}"
TEST_DB_NETWORK="${TEST_DB_NETWORK:-ai-pipeline_default}"
APP_PORT="${APP_PORT:-8000}"
PYTHON="${PYTHON:-python3}"

TEST_DB_NAME="${TEST_DB_NAME:-sales-db}"
TEST_DB_IMAGE="${TEST_DB_IMAGE:-postgres:16-alpine}"
TEST_DB_USER="${TEST_DB_USER:-sales_user}"
TEST_DB_PASSWORD="${TEST_DB_PASSWORD:-sales_pw}"
TEST_DB_DATABASE="${TEST_DB_DATABASE:-sales}"
TEST_DB_BINDING_NAME="${TEST_DB_BINDING_NAME:-Sales Prod}"

TEST_DB2_NAME="${TEST_DB2_NAME:-inventory-db}"
TEST_DB2_IMAGE="${TEST_DB2_IMAGE:-mysql:8.4}"
TEST_DB2_USER="${TEST_DB2_USER:-inv_user}"
TEST_DB2_PASSWORD="${TEST_DB2_PASSWORD:-inv_pw}"
TEST_DB2_DATABASE="${TEST_DB2_DATABASE:-inventory}"
TEST_DB2_ROOT_PASSWORD="${TEST_DB2_ROOT_PASSWORD:-inv_root_pw}"
TEST_DB2_BINDING_NAME="${TEST_DB2_BINDING_NAME:-Inventory Prod}"

# Prefer the app container's actual network so the DBs are reachable by hostname.
NET=$(docker inspect "$APP_CONTAINER" --format '{{range $k,$v := .NetworkSettings.Networks}}{{$k}}{{end}}' 2>/dev/null || true)
[ -n "$NET" ] || NET="$TEST_DB_NETWORK"
echo "→ using docker network $NET"

docker rm -f "$TEST_DB_NAME" >/dev/null 2>&1 || true
echo "→ creating Postgres $TEST_DB_NAME"
docker run -d --name "$TEST_DB_NAME" --network "$NET" \
  -e POSTGRES_DB="$TEST_DB_DATABASE" -e POSTGRES_USER="$TEST_DB_USER" -e POSTGRES_PASSWORD="$TEST_DB_PASSWORD" \
  "$TEST_DB_IMAGE" >/dev/null
echo "→ waiting for Postgres"
for i in $(seq 1 60); do docker exec "$TEST_DB_NAME" psql -U "$TEST_DB_USER" -d "$TEST_DB_DATABASE" -c "SELECT 1" >/dev/null 2>&1 && break; sleep 1; done
echo "→ seeding sales table (product, amount)"
docker exec "$TEST_DB_NAME" psql -U "$TEST_DB_USER" -d "$TEST_DB_DATABASE" -v ON_ERROR_STOP=1 \
  -c "CREATE TABLE IF NOT EXISTS sales (id SERIAL PRIMARY KEY, product TEXT NOT NULL, amount NUMERIC NOT NULL); INSERT INTO sales (product, amount) VALUES ('widget',19.99),('gadget',49.50),('gizmo',12.00),('sprocket',7.25);" >/dev/null

docker rm -f "$TEST_DB2_NAME" >/dev/null 2>&1 || true
echo "→ creating MySQL $TEST_DB2_NAME"
docker run -d --name "$TEST_DB2_NAME" --network "$NET" \
  -e MYSQL_DATABASE="$TEST_DB2_DATABASE" -e MYSQL_USER="$TEST_DB2_USER" -e MYSQL_PASSWORD="$TEST_DB2_PASSWORD" \
  -e MYSQL_ROOT_PASSWORD="$TEST_DB2_ROOT_PASSWORD" \
  "$TEST_DB2_IMAGE" >/dev/null
echo "→ waiting for MySQL (first boot initialises the data dir, ~20-40s)"
for i in $(seq 1 90); do docker exec "$TEST_DB2_NAME" mysql -u"$TEST_DB2_USER" -p"$TEST_DB2_PASSWORD" -e "SELECT 1" "$TEST_DB2_DATABASE" >/dev/null 2>&1 && break; sleep 1; done
echo "→ seeding inventory table (warehouse, item, quantity)"
docker exec "$TEST_DB2_NAME" mysql -u"$TEST_DB2_USER" -p"$TEST_DB2_PASSWORD" "$TEST_DB2_DATABASE" \
  -e "CREATE TABLE IF NOT EXISTS inventory (id INT AUTO_INCREMENT PRIMARY KEY, warehouse VARCHAR(64) NOT NULL, item VARCHAR(64) NOT NULL, quantity INT NOT NULL); INSERT INTO inventory (warehouse, item, quantity) VALUES ('north','bolts',1200),('north','nuts',3400),('south','washers',560),('east','screws',890);" 2>/dev/null

curl -sf "http://localhost:$APP_PORT/health" >/dev/null 2>&1 || { echo "✗ app not running — run 'make up' first"; exit 1; }

register() {
  name="$1"; dialect="$2"; host="$3"; port="$4"; db="$5"; user="$6"; pass="$7"
  echo "→ registering binding '$name' ($dialect)"
  for id in $(curl -s "http://localhost:$APP_PORT/resources/db-connections" | "$PYTHON" -c "import sys,json;[print(c['id']) for c in json.load(sys.stdin) if c['name']=='$name']" 2>/dev/null); do
    curl -s -X DELETE "http://localhost:$APP_PORT/resources/db-connections/$id" >/dev/null; done
  resp=$(curl -s -X POST "http://localhost:$APP_PORT/resources/db-connections" -H 'Content-Type: application/json' \
    -d "{\"name\":\"$name\",\"dialect\":\"$dialect\",\"host\":\"$host\",\"port\":$port,\"database\":\"$db\",\"username\":\"$user\",\"password\":\"$pass\"}")
  echo "$resp" | grep -q '"id"' \
    && echo "✓ binding '$name' → $dialect host '$host'" \
    || { echo "✗ binding '$name' failed: $resp"; echo "  (is CREDENTIALS_ENCRYPTION_KEY a valid Fernet key in .env?)"; exit 1; }
}
register "$TEST_DB_BINDING_NAME"  postgresql "$TEST_DB_NAME"  5432 "$TEST_DB_DATABASE"  "$TEST_DB_USER"  "$TEST_DB_PASSWORD"
register "$TEST_DB2_BINDING_NAME" mysql      "$TEST_DB2_NAME" 3306 "$TEST_DB2_DATABASE" "$TEST_DB2_USER" "$TEST_DB2_PASSWORD"
echo "✓ test DBs ready — 2 bindings registered ('$TEST_DB_BINDING_NAME', '$TEST_DB2_BINDING_NAME')"
