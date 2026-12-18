"""FastAPI application for Storm Desk.

Serves:
- GET  /api/health              Dataset & SQLite health stats
- GET  /api/metrics             SQL-aggregated extraction timing, retry, and token telemetry
- POST /api/ask                 Plain-English Q&A with deterministic SQL + FTS5 + exact quotes
- GET  /api/reports             Browse/filter all storm reports (for initial table & map view)
- GET  /api/reports/{report_id} Single report details with raw text and extracted quotes
- GET  /, /metrics              Built React frontend (when `frontend/dist` exists)
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from adk_app.storm_desk_agent.providers import discover_providers
from backend.db import (
    get_connection,
    get_db_stats,
    get_extraction_metrics,
    init_db,
    serialize_report_row,
)
from backend.qa import answer_question
from backend.qa.adk_agent import StormDeskADKService
from backend.qa.direct_agent import answer_question_direct

load_dotenv()

logger = logging.getLogger("storm_desk")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s", "%H:%M:%S")
    )
    logger.addHandler(_handler)
logger.setLevel(logging.INFO)
logger.propagate = False

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = Path(os.getenv("STORM_CSV_PATH", PROJECT_ROOT / "data/source/storm_reports.csv"))
JSONL_PATH = Path(os.getenv("STORM_JSONL_PATH", PROJECT_ROOT / "data/out/records.jsonl"))
METRICS_PATH = Path(
    os.getenv("STORM_METRICS_PATH", PROJECT_ROOT / "data/metrics/extraction_runs.jsonl")
)
DB_PATH = Path(os.getenv("STORM_DB_PATH", PROJECT_ROOT / "data/db/storm_desk.db"))
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=500)
    engine: Literal["planner", "adk"] = "planner"
    session_id: str | None = Field(default=None, max_length=100)
    provider: Literal["gemini", "groq", "ollama"] | None = None
    model: str | None = Field(default=None, max_length=120)


def create_app(
    csv_path: Path = CSV_PATH,
    jsonl_path: Path = JSONL_PATH,
    db_path: Path = DB_PATH,
    metrics_path: Path | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        resolved_metrics = (
            metrics_path
            if metrics_path is not None
            else (METRICS_PATH if jsonl_path == JSONL_PATH else jsonl_path.parent / "extraction_runs.jsonl")
        )
        init_db(
            csv_path=csv_path,
            jsonl_path=jsonl_path,
            db_path=db_path,
            metrics_path=resolved_metrics,
        )
        app.state.db_path = db_path
        app.state.csv_path = csv_path
        app.state.jsonl_path = jsonl_path
        app.state.metrics_path = resolved_metrics
        app.state.adk_service = StormDeskADKService()
        yield

    app = FastAPI(
        title="Storm Desk API",
        version="0.1.0",
        description="Source-grounded Q&A over NOAA US storm reports for insurance underwriting.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:8000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        conn = get_connection(app.state.db_path)
        try:
            stats = get_db_stats(conn)
        finally:
            conn.close()
        catalog = discover_providers(check_ollama=True)
        adk_ready = len(catalog["providers"]) > 0
        return {
            "status": "ok",
            "llm_provider": catalog["default_provider"],
            "qa_model": catalog["default_model"],
            "agent_model": catalog["default_model"],
            "adk_available": adk_ready,
            "extract_model": os.getenv("GEMINI_EXTRACT_MODEL") or os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite"),
            **stats,
        }

    @app.get("/api/models")
    def models() -> dict[str, Any]:
        return discover_providers(check_ollama=True)

    @app.get("/api/metrics")
    def metrics() -> dict[str, Any]:
        conn = get_connection(app.state.db_path)
        try:
            return get_extraction_metrics(conn)
        finally:
            conn.close()

    @app.post("/api/ask")
    async def ask(payload: AskRequest) -> dict[str, Any]:
        # Both engines share the exact same read-only SQLite + FTS5 tools:
        # - engine="adk"     -> Google ADK agent with multi-turn session memory
        # - engine="planner" -> Native direct HTTP tool-calling loop (no ADK, no memory)
        # If no API key is configured (or provider errors), both fall back cleanly
        # to the offline deterministic heuristic planner.
        logger.info(
            "[ASK] engine=%s provider=%s model=%s session=%s q=%r",
            payload.engine,
            payload.provider or "default",
            payload.model or "default",
            payload.session_id if payload.engine == "adk" else "stateless",
            payload.question[:100],
        )
        try:
            if payload.engine == "adk":
                return await app.state.adk_service.ask(
                    app.state.db_path,
                    payload.question,
                    session_id=payload.session_id,
                    stateless=False,
                    provider=payload.provider,
                    model=payload.model,
                )
            return await answer_question_direct(
                app.state.db_path,
                payload.question,
                provider=payload.provider,
                model=payload.model,
            )
        except Exception as exc:
            logger.warning(
                "[ASK][FALLBACK] engine=%s provider=%s model=%s err=%s",
                payload.engine,
                payload.provider or "default",
                payload.model or "default",
                str(exc)[:180],
            )
            conn = get_connection(app.state.db_path)
            try:
                fallback = answer_question(conn, payload.question, use_llm=False)
            finally:
                conn.close()
            fallback["planner_used"] = f"{fallback['planner_used']} (offline fallback)"
            fallback["session_id"] = payload.session_id if payload.engine == "adk" else None
            fallback.setdefault("stats", {})["fallback_reason"] = str(exc)[:200]
            return fallback

    @app.delete("/api/sessions/{session_id}")
    async def clear_session(session_id: str) -> dict[str, Any]:
        await app.state.adk_service.delete_session(session_id)
        return {"status": "cleared", "session_id": session_id}

    @app.get("/api/reports")
    def list_reports(
        state: str | None = Query(default=None),
        event_type: str | None = Query(default=None),
        limit: int = Query(default=500, ge=1, le=5000),
    ) -> dict[str, Any]:
        clauses: list[str] = []
        params: list[Any] = []
        if state:
            clauses.append("LOWER(state) = LOWER(?)")
            params.append(state)
        if event_type:
            clauses.append("LOWER(event_type) = LOWER(?)")
            params.append(event_type)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        conn = get_connection(app.state.db_path)
        try:
            rows = conn.execute(
                f"SELECT * FROM reports {where_sql} ORDER BY date DESC, id ASC LIMIT ?",
                [*params, limit],
            ).fetchall()
        finally:
            conn.close()

        serialized = [serialize_report_row(r) for r in rows]
        mapped = sum(1 for r in serialized if r["lat"] is not None and r["lon"] is not None)
        return {
            "reports": serialized,
            "map_stats": {
                "total_matching": len(serialized),
                "mapped_count": mapped,
                "unmapped_count": len(serialized) - mapped,
            },
        }

    @app.get("/api/reports/{report_id}")
    def get_report(report_id: str) -> dict[str, Any]:
        conn = get_connection(app.state.db_path)
        try:
            row = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
        finally:
            conn.close()
        if row is None:
            raise HTTPException(status_code=404, detail=f"Report {report_id!r} not found.")
        return serialize_report_row(row)

    # Serve built React frontend on the same port (localhost:8000) when available
    if FRONTEND_DIST.exists():
        assets_dir = FRONTEND_DIST / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/", include_in_schema=False)
        @app.get("/metrics", include_in_schema=False)
        def serve_index() -> FileResponse:
            return FileResponse(FRONTEND_DIST / "index.html")

    return app


app = create_app()
