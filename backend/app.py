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

import base64
from collections import deque
from datetime import datetime, timezone
import hmac
import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import httpx
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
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
from backend.slack import notify_billing_alert, notify_single_query_result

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
CSV_PATH = Path(os.getenv("STORM_CSV_PATH", PROJECT_ROOT / "data/source"))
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


def _verify_internal_auth(request: Request) -> None:
    """Authenticate internal sync / Pub/Sub push calls via shared token or Google OIDC JWT."""
    expected_token = os.getenv("INTERNAL_SYNC_TOKEN", "").strip()
    expected_sa = os.getenv("PUBSUB_PUSH_SA_EMAIL", "").strip().lower()

    provided_token = request.headers.get("X-Internal-Sync-Token", "").strip()
    if expected_token and provided_token and hmac.compare_digest(provided_token, expected_token):
        return

    auth_header = request.headers.get("Authorization", "").strip()
    if expected_sa and auth_header.lower().startswith("bearer "):
        id_token = auth_header[7:].strip()
        if id_token:
            try:
                resp = httpx.get(
                    "https://oauth2.googleapis.com/tokeninfo",
                    params={"id_token": id_token},
                    timeout=5.0,
                )
                if resp.status_code == 200:
                    claims = resp.json()
                    email = str(claims.get("email") or "").strip().lower()
                    verified = str(claims.get("email_verified") or "").lower() == "true"
                    if verified and email == expected_sa:
                        return
            except Exception as exc:
                logger.warning("[AUTH] OIDC verification failed: %s", str(exc)[:160])

    if not expected_token and not expected_sa:
        raise HTTPException(
            status_code=503,
            detail="Internal auth is not configured (set INTERNAL_SYNC_TOKEN or PUBSUB_PUSH_SA_EMAIL).",
        )
    raise HTTPException(status_code=401, detail="Unauthorized internal request.")


def _parse_gcs_pubsub_event(body: dict[str, Any]) -> tuple[str, str, str]:
    """Extract `(event_type, bucket_id, object_id)` from a GCS Pub/Sub push envelope."""
    message = body.get("message") if isinstance(body.get("message"), dict) else {}
    attrs = message.get("attributes") if isinstance(message.get("attributes"), dict) else {}

    event_type = str(attrs.get("eventType") or "")
    bucket_id = str(attrs.get("bucketId") or "")
    object_id = str(attrs.get("objectId") or "")

    if (not bucket_id or not object_id) and isinstance(message.get("data"), str):
        try:
            decoded = json.loads(base64.b64decode(message["data"]).decode("utf-8"))
            if isinstance(decoded, dict):
                bucket_id = bucket_id or str(decoded.get("bucket") or "")
                object_id = object_id or str(decoded.get("name") or "")
        except Exception:
            pass

    return event_type, bucket_id, object_id


def _trigger_cloud_run_extract_job(object_id: str) -> dict[str, Any]:
    """Trigger the Cloud Run Extraction Job via Cloud Run Jobs v2 REST API using Metadata token."""
    project_id = os.getenv("GCP_PROJECT_ID", "").strip()
    region = os.getenv("GCP_REGION", "us-central1").strip()
    job_name = os.getenv("EXTRACT_JOB_NAME", "").strip()
    if not project_id or not job_name:
        raise HTTPException(
            status_code=503,
            detail="Cloud Run Job trigger not configured (set GCP_PROJECT_ID and EXTRACT_JOB_NAME).",
        )

    token_resp = httpx.get(
        "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token",
        headers={"Metadata-Flavor": "Google"},
        timeout=5.0,
    )
    token_resp.raise_for_status()
    access_token = token_resp.json()["access_token"]

    run_url = f"https://run.googleapis.com/v2/projects/{project_id}/locations/{region}/jobs/{job_name}:run"
    payload = {
        "overrides": {
            "containerOverrides": [
                {
                    "env": [
                        {"name": "TARGET_CSV_OBJECT", "value": object_id},
                    ]
                }
            ]
        }
    }
    resp = httpx.post(
        run_url,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=15.0,
    )
    resp.raise_for_status()
    data = resp.json()
    return {
        "job": job_name,
        "execution": data.get("metadata", {}).get("name") or data.get("name") or "started",
    }


def _parse_budget_pubsub_event(body: dict[str, Any]) -> dict[str, Any]:
    """Decode the JSON payload inside a GCP Billing Budget Pub/Sub push message."""
    message = body.get("message") if isinstance(body.get("message"), dict) else {}
    raw_data = message.get("data")
    if isinstance(raw_data, str) and raw_data.strip():
        try:
            decoded = json.loads(base64.b64decode(raw_data).decode("utf-8"))
            if isinstance(decoded, dict):
                return decoded
        except Exception:
            pass
    return body if isinstance(body, dict) else {}


def _disable_gcp_project_billing(project_id: str) -> dict[str, Any]:
    """Unlink billing from `project_id` via Cloud Billing REST API using Metadata token."""
    token_resp = httpx.get(
        "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token",
        headers={"Metadata-Flavor": "Google"},
        timeout=5.0,
    )
    token_resp.raise_for_status()
    access_token = token_resp.json()["access_token"]
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }
    billing_url = f"https://cloudbilling.googleapis.com/v1/projects/{project_id}/billingInfo"
    info_resp = httpx.get(billing_url, headers=headers, timeout=10.0)
    info_resp.raise_for_status()
    if not info_resp.json().get("billingEnabled", True):
        return {"billing_enabled": False, "already_disabled": True}

    disable_resp = httpx.put(
        billing_url,
        headers=headers,
        json={"billingAccountName": ""},
        timeout=10.0,
    )
    disable_resp.raise_for_status()
    return {"billing_enabled": False, "already_disabled": False}


class _AskRateLimiter:
    """Lightweight in-memory per-IP/minute and daily global rate limiter for `/api/ask`."""

    def __init__(self, per_min: int | None = None, daily_global: int | None = None) -> None:
        self.per_min = (
            int(os.getenv("ASK_RATE_LIMIT_PER_MIN", "15")) if per_min is None else per_min
        )
        self.daily_global = (
            int(os.getenv("ASK_DAILY_GLOBAL_LIMIT", "1000"))
            if daily_global is None
            else daily_global
        )
        self._lock = threading.Lock()
        self._ip_hits: dict[str, deque[float]] = {}
        self._day_key: str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self._day_count: int = 0

    def check(self, client_ip: str) -> None:
        if os.getenv("PYTEST_CURRENT_TEST") and os.getenv("ASK_RATE_LIMIT_IN_TESTS") != "1":
            return
        now = time.monotonic()
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self._lock:
            if today != self._day_key:
                self._day_key = today
                self._day_count = 0
            if self.daily_global > 0 and self._day_count >= self.daily_global:
                raise HTTPException(
                    status_code=429,
                    detail="Daily query limit reached. Please try again tomorrow.",
                    headers={"Retry-After": "3600"},
                )
            if self.per_min > 0:
                if len(self._ip_hits) > 1000:
                    cutoff = now - 60.0
                    self._ip_hits = {
                        ip: dq for ip, dq in self._ip_hits.items() if dq and dq[-1] > cutoff
                    }
                dq = self._ip_hits.setdefault(client_ip, deque())
                cutoff = now - 60.0
                while dq and dq[0] <= cutoff:
                    dq.popleft()
                if len(dq) >= self.per_min:
                    retry_after = max(1, int(60.0 - (now - dq[0])))
                    raise HTTPException(
                        status_code=429,
                        detail=f"Too many requests ({self.per_min}/min limit). Please wait {retry_after}s.",
                        headers={"Retry-After": str(retry_after)},
                    )
                dq.append(now)
            self._day_count += 1


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For", "").strip()
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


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
        app.state.sync_lock = threading.Lock()
        app.state.rate_limiter = _AskRateLimiter()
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
            "data_source": "gcs" if str(app.state.csv_path).startswith("/mnt/gcs") else "local",
            "llm_provider": catalog["default_provider"],
            "qa_model": catalog["default_model"],
            "agent_model": catalog["default_model"],
            "adk_available": adk_ready,
            "extract_model": os.getenv("GEMINI_EXTRACT_MODEL") or os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite"),
            **stats,
        }

    @app.post("/internal/sync")
    def internal_sync(request: Request) -> dict[str, Any]:
        """Incrementally resync local SQLite + FTS5 from mounted CSV/JSONL/metrics directories."""
        _verify_internal_auth(request)
        with app.state.sync_lock:
            stats = init_db(
                csv_path=app.state.csv_path,
                jsonl_path=app.state.jsonl_path,
                db_path=app.state.db_path,
                metrics_path=app.state.metrics_path,
            )
        logger.info(
            "[SYNC] Refreshed SQLite from %s + %s -> total=%s extracted=%s",
            app.state.csv_path,
            app.state.jsonl_path,
            stats.get("total_reports"),
            stats.get("extracted_reports"),
        )
        return {"status": "synced", **stats}

    @app.post("/internal/pubsub-ingest")
    async def pubsub_ingest(request: Request) -> JSONResponse:
        """Handle GCS OBJECT_FINALIZE Pub/Sub push for raw/*.csv and trigger Cloud Run Job."""
        _verify_internal_auth(request)
        body = await request.json()
        event_type, bucket_id, object_id = _parse_gcs_pubsub_event(body)
        expected_bucket = os.getenv("GCS_DATA_BUCKET", "").strip()

        if event_type and event_type != "OBJECT_FINALIZE":
            return JSONResponse(
                status_code=200,
                content={"status": "ignored", "reason": f"eventType={event_type}"},
            )
        if expected_bucket and bucket_id and bucket_id != expected_bucket:
            return JSONResponse(
                status_code=200,
                content={"status": "ignored", "reason": f"bucket={bucket_id}"},
            )
        if (
            not object_id
            or ".." in object_id
            or not object_id.startswith("raw/")
            or not object_id.lower().endswith(".csv")
        ):
            return JSONResponse(
                status_code=200,
                content={"status": "ignored", "reason": f"object={object_id!r}"},
            )

        logger.info("[PUBSUB] Received new CSV upload gs://%s/%s -> triggering extract job", bucket_id, object_id)
        job_info = _trigger_cloud_run_extract_job(object_id)
        return JSONResponse(
            status_code=202,
            content={"status": "triggered", "bucket": bucket_id, "object": object_id, **job_info},
        )

    @app.post("/internal/billing-killswitch")
    async def billing_killswitch(request: Request, background_tasks: BackgroundTasks) -> JSONResponse:
        """Pub/Sub push handler for GCP Budget alerts: unlinks billing if actual spend >= budget."""
        _verify_internal_auth(request)
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {exc}") from exc

        budget_data = _parse_budget_pubsub_event(body)
        project_id = os.getenv("GCP_PROJECT_ID", "").strip()
        if not project_id:
            raise HTTPException(status_code=503, detail="GCP_PROJECT_ID is not configured.")

        try:
            cost_amount = float(budget_data.get("costAmount", 0.0))
            budget_amount = float(budget_data.get("budgetAmount", 0.0))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid budget amounts: {exc}") from exc

        currency = str(budget_data.get("currencyCode") or "USD")
        budget_name = str(budget_data.get("budgetDisplayName") or "Storm Desk Monthly Budget")

        if budget_amount <= 0 or cost_amount < budget_amount:
            logger.info(
                "[BILLING] Spend %.2f %s below budget %.2f %s — no action taken.",
                cost_amount,
                currency,
                budget_amount,
                currency,
            )
            if budget_amount > 0 and cost_amount >= budget_amount * 0.5:
                background_tasks.add_task(
                    notify_billing_alert,
                    project_id=project_id,
                    cost_amount=cost_amount,
                    budget_amount=budget_amount,
                    currency=currency,
                    action="warning_only",
                    budget_name=budget_name,
                )
            return JSONResponse(
                status_code=200,
                content={
                    "status": "ok",
                    "action": "none",
                    "cost_amount": cost_amount,
                    "budget_amount": budget_amount,
                },
            )

        logger.warning(
            "[BILLING][KILLSWITCH] Spend %.2f %s >= budget %.2f %s — disabling billing on %s!",
            cost_amount,
            currency,
            budget_amount,
            currency,
            project_id,
        )
        result = _disable_gcp_project_billing(project_id)
        action = "already_disabled" if result.get("already_disabled") else "billing_disabled"
        background_tasks.add_task(
            notify_billing_alert,
            project_id=project_id,
            cost_amount=cost_amount,
            budget_amount=budget_amount,
            currency=currency,
            action=action,
            budget_name=budget_name,
        )
        return JSONResponse(
            status_code=200,
            content={
                "status": action,
                "project_id": project_id,
                "cost_amount": cost_amount,
                "budget_amount": budget_amount,
            },
        )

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
    async def ask(
        payload: AskRequest,
        request: Request,
        background_tasks: BackgroundTasks,
    ) -> dict[str, Any]:
        app.state.rate_limiter.check(_client_ip(request))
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
            result = await answer_question_direct(
                app.state.db_path,
                payload.question,
                provider=payload.provider,
                model=payload.model,
            )
            background_tasks.add_task(notify_single_query_result, payload.question, result)
            return result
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
            if payload.engine == "planner":
                background_tasks.add_task(notify_single_query_result, payload.question, fallback)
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
