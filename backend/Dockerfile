# Build context: repository root (see docker-compose.yml)
FROM node:24-slim AS node

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
ARG APP_VERSION=dev
ENV APP_VERSION=${APP_VERSION}

WORKDIR /app/backend
COPY backend/requirements.txt backend/requirements.lock ./
# requirements.txt = what we depend on; requirements.lock = the exact tested versions (see its header).
RUN pip install -r requirements.txt -c requirements.lock

# Subscription CLIs for LLM_BACKEND=claude-cli / codex-cli (docs/subscription-login.md).
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
# Pinned to the versions the app was tested with; bump deliberately (docker compose build --build-arg ...).
ARG CLAUDE_CODE_VERSION=2.1.332
ARG CODEX_VERSION=0.172.0
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION} @openai/codex@${CODEX_VERSION} \
    && npm cache clean --force
# Their logins live on the `cli` volume (shared by api + worker), never in the image or the app's config.
ENV CLAUDE_CONFIG_DIR=/data/cli/claude CODEX_HOME=/data/cli/codex HOME=/data/cli/home

COPY backend/ /app/backend/
COPY scripts/ /app/scripts/
COPY config/ /app/config/

RUN useradd --system --uid 1000 --home /app app && mkdir -p /data/files /data/cli/claude /data/cli/codex /data/cli/home && chown -R app:app /data
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"

# Apply migrations, then serve.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips '*'"]
