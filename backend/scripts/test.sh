#!/usr/bin/env bash
# Run the backend test suite against a throwaway PostgreSQL 17 container.
#   scripts/test.sh               # all tests except the SeaweedFS integration test
#   scripts/test.sh -m seaweed    # only the SeaweedFS integration test (needs Docker)
#   scripts/test.sh -k files -x   # any pytest arguments
set -euo pipefail

cd "$(dirname "$0")/.."

NAME="hc-backend-test-pg-$$-$RANDOM"
PASSWORD="test-$RANDOM-$RANDOM"

cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT INT TERM

docker run -d --rm --name "$NAME" \
  -e POSTGRES_USER=homecloud -e POSTGRES_PASSWORD="$PASSWORD" -e POSTGRES_DB=homecloud_test \
  -p 127.0.0.1::5432 postgres:17 >/dev/null

PORT="$(docker port "$NAME" 5432/tcp | head -n1 | awk -F: '{print $NF}')"

for _ in $(seq 1 60); do
  if docker exec "$NAME" pg_isready -U homecloud -d homecloud_test -h 127.0.0.1 >/dev/null 2>&1; then
    break
  fi
  sleep 0.5
done

export HC_TEST_DATABASE_URL="postgresql+psycopg://homecloud:${PASSWORD}@127.0.0.1:${PORT}/homecloud_test"
uv run --frozen pytest "$@"
