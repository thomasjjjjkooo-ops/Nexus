FROM ghcr.io/astral-sh/uv:0.11.6 AS uv

FROM python:3.12.16-slim-bookworm

COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_NO_MANAGED_PYTHON=1

COPY apps/server/pyproject.toml apps/server/uv.lock ./
COPY apps/server/src ./src
RUN uv sync --locked --no-dev --no-editable \
    && install -d -m 0750 -o 10001 -g 10001 /data
COPY apps/server/alembic.ini ./
COPY apps/server/migrations ./migrations

USER 10001:10001
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn nexus_server.main:app --host 0.0.0.0 --port 8000 --no-proxy-headers"]
