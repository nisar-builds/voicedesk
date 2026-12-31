# syntax=docker/dockerfile:1

# ---------------------------------------------------------------------------
# 1. Build the React app
# ---------------------------------------------------------------------------
FROM node:22-slim AS web

WORKDIR /web
# package.json and the lockfile first, so a source-only change does not
# reinstall node_modules on every build.
COPY web/package.json web/package-lock.json ./
RUN npm ci

COPY web/ ./
RUN npm run build


# ---------------------------------------------------------------------------
# 2. Install Python dependencies
# ---------------------------------------------------------------------------
FROM python:3.13-slim AS deps

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

# Same trick: dependencies resolve from these two files alone, so they are
# cached until one of them actually changes.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-dev


# ---------------------------------------------------------------------------
# 3. The image that runs
# ---------------------------------------------------------------------------
FROM python:3.13-slim

# Not root. The app reads a database and writes nothing to disk, so there is
# no reason for it to be able to.
RUN useradd --create-home --uid 10001 voicedesk

WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY --from=deps /app/.venv /app/.venv
COPY --chown=voicedesk:voicedesk alembic.ini ./
COPY --chown=voicedesk:voicedesk alembic/ ./alembic/
COPY --chown=voicedesk:voicedesk app/ ./app/
COPY --chown=voicedesk:voicedesk scripts/ ./scripts/
COPY --from=web --chown=voicedesk:voicedesk /web/dist ./web/dist

USER voicedesk
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status == 200 else 1)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
