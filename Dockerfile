# Stage 1: Build React + Leaflet static bundle
FROM node:22-slim AS frontend-builder

WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: Python runtime serving FastAPI + ADK + built React UI + SQLite/FTS5
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_NO_DEV=1 \
    PORT=8080

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

# Install locked runtime dependencies
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

# Copy application packages & git-tracked dataset
COPY adk_app ./adk_app
COPY backend ./backend
COPY extraction ./extraction
COPY data/source ./data/source
COPY data/out ./data/out
COPY data/metrics ./data/metrics
COPY --from=frontend-builder /frontend/dist ./frontend/dist

# Pre-build SQLite + FTS5 index from all *.csv files in data/source/ for fast Cloud Run cold starts
RUN uv run python -c "\
from pathlib import Path; \
from backend.db import init_db; \
init_db(Path('data/source'), Path('data/out/records.jsonl'), Path('data/db/storm_desk.db'), metrics_path=Path('data/metrics/extraction_runs.jsonl'))"

EXPOSE 8080

CMD ["sh", "-c", "exec uv run uvicorn backend.app:app --host 0.0.0.0 --port ${PORT:-8080}"]
