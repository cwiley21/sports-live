# Railway API image. Built from the uv lockfile; no secrets are baked in.
FROM ghcr.io/astral-sh/uv:python3.12-trixie-slim AS builder
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0 UV_NO_DEV=1
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-install-project --no-dev

FROM python:3.12-slim-trixie
# LightGBM links libgomp; the slim image does not include it.
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
RUN groupadd --system --gid 1000 app && useradd --system --uid 1000 --gid app --create-home app
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY main.py alembic.ini ./
COPY alembic ./alembic
COPY src ./src
# The Lab export default dir is relative ("exports"); /app is root-owned, so make it writable.
RUN mkdir -p /app/exports && chown app:app /app/exports
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER app
# Exec form via sh so $PORT expands; exec makes uvicorn the main process so SIGTERM reaches it.
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
