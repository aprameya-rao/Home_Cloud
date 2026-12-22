#!/bin/sh
# backend  -> run migrations, then serve the API on :8000
# worker   -> replication worker (waits for DB/migrations itself)
# anything else is exec'd as-is (e.g. `python -m app.worker`, `alembic current`).
set -eu
cd /app

case "${1:-backend}" in
  backend)
    alembic upgrade head
    exec uvicorn --factory app.main:create_app \
      --host 0.0.0.0 --port 8000 \
      --proxy-headers --forwarded-allow-ips='*' \
      --no-server-header
    ;;
  worker)
    exec python -m app.worker
    ;;
  *)
    exec "$@"
    ;;
esac
