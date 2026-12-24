FROM ghcr.io/astral-sh/uv:0.11.6 AS uv
FROM docker:29.10.1-cli@sha256:4e60c31615e83523afbb59773b25d055c0da9edcd5f80a4c6a6eebad49de1a25 AS docker-cli

FROM python:3.12.16-slim-bookworm

COPY --from=uv /uv /usr/local/bin/uv
COPY --from=docker-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker-cli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_NO_MANAGED_PYTHON=1 \
    NEXUS_ALEMBIC_CONFIG=/app/alembic.ini \
    NEXUS_CATALOG_DIR=/app/catalog/templates

COPY apps/server/pyproject.toml apps/server/uv.lock ./
COPY apps/server/src ./src
RUN uv sync --locked --no-dev --no-editable \
    && install -d -m 0750 -o 10001 -g 10001 /data /network/caddy /network/mihomo /network/singbox
COPY apps/server/alembic.ini ./
COPY apps/server/migrations ./migrations
COPY catalog/templates ./catalog/templates

USER 10001:10001
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn nexus_server.main:app --host 0.0.0.0 --port 8000 --no-proxy-headers --no-access-log"]
