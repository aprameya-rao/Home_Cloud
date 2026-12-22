# syntax=docker/dockerfile:1
# HomeCloud backend + worker image (same image, different command).

FROM python:3.13-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.13 \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/app/.venv/bin:$PATH
RUN groupadd --system --gid 10001 homecloud \
 && useradd --system --uid 10001 --gid homecloud --home-dir /app --shell /usr/sbin/nologin homecloud
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod 0755 /usr/local/bin/docker-entrypoint.sh && python -m compileall -q app alembic \
 && install -d -o homecloud -g homecloud -m 0700 /spool
# /spool: upload spool (HC_UPLOAD_TMP_DIR=/spool in compose). No VOLUME directive (the worker
# must not get an anonymous volume); a fresh named volume mounted there inherits 0700/10001.
USER homecloud
EXPOSE 8000
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["backend"]
