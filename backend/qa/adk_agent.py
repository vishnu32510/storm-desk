"""FastAPI session & grounding adapter for the canonical Google ADK Storm Desk agent.

The agent definition (`root_agent`), prompts, and read-only SQLite/FTS5 tools live in
`adk_app/storm_desk_agent/` following Google ADK's standard package layout so the exact
same agent powers both:
- Storm Desk's custom React + Leaflet app (`./scripts/start.sh` on http://localhost:8000)
- Google's built-in ADK Developer Web UI (`uv run adk web adk_app --port 8001`)
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from adk_app.storm_desk_agent.agent import (
    create_storm_desk_agent,
    resolve_agent_model,
    root_agent,
)
from adk_app.storm_desk_agent.prompts import ADK_SYSTEM_INSTRUCTION
from adk_app.storm_desk_agent.tools import (
    REPORT_ID_RE,
    TurnContext as _TurnContext,
    open_readonly_connection,
    run_readonly_sql,
    search_reports_fts,
    select_citations,
    turn_ctx_var as _turn_ctx_var,
    validate_readonly_sql,
)
from backend.db import get_connection, serialize_report_row
from backend.planner import _UNANSWERABLE_PATTERNS
from backend.qa.citations import extract_verbatim_snippet
from backend.qa.models import AskResponse, Citation, map_stats_from_rows
from backend.qa.sql import METRIC_COLUMN_MAP

APP_NAME = "storm_desk"
DEFAULT_USER_ID = "underwriter"
logger = logging.getLogger("storm_desk.adk")

__all__ = [
    "ADK_SYSTEM_INSTRUCTION",
    "StormDeskADKService",
    "_TurnContext",
    "_build_grounding_from_sqlite",
    "_turn_ctx_var",
    "open_readonly_connection",
    "root_agent",
    "run_readonly_sql",
    "search_reports_fts",
    "select_citations",
    "validate_readonly_sql",
]


def _infer_cited_field(ctx: _TurnContext) -> str:
    if ctx.cited_field and ctx.cited_field != "auto":
        return ctx.cited_field
    if ctx.used_fts and ctx.fts_terms:
        return "text"
    sql_blob = " ".join(
        c.get("sql", "") for c in ctx.tool_calls if c.get("tool") == "run_readonly_sql"
    ).lower()
    for field_name in (
        "property_damage_usd",
        "deaths",
        "injuries",
        "hail_size_in",
        "wind_speed_mph",
        "tornado_rating",
    ):
        if field_name in sql_blob:
            return field_name
    if "report_damaged" in sql_blob:
        return "damaged"
    return "event_type"


def _build_grounding_from_sqlite(
    db_path: Path,
    report_ids: list[str],
    cited_field: str,
    fts_terms: list[str],
) -> tuple[list[Citation], list[dict[str, Any]], list[sqlite3.Row]]:
    """Deterministically fetch rows and verbatim quotes from SQLite for `report_ids`."""
    if not report_ids:
        return [], [], []

    ordered_ids = list(dict.fromkeys(report_ids))[:100]
    placeholders = ", ".join("?" for _ in ordered_ids)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            f"SELECT * FROM reports WHERE id IN ({placeholders})",
            ordered_ids,
        ).fetchall()
    finally:
        conn.close()

    by_id = {r["id"]: r for r in rows}
    ordered_rows = [by_id[rid] for rid in ordered_ids if rid in by_id]

    citations: list[Citation] = []
    quotes_by_report: dict[str, list[str]] = {}

    for row in ordered_rows[:25]:
        rid = row["id"]
        picked: tuple[str, Any, str] | None = None

        if cited_field in METRIC_COLUMN_MAP and cited_field != "reports":
            col, quote_col, _ = METRIC_COLUMN_MAP[cited_field]
            if quote_col and row[quote_col]:
                val = row["tornado_rating"] if cited_field == "tornado_rating" else row[col]
                picked = (cited_field, val, row[quote_col])
        elif cited_field == "damaged":
            try:
                damaged_items = json.loads(row["damaged_json"] or "[]")
            except json.JSONDecodeError:
                damaged_items = []
            if damaged_items and damaged_items[0].get("quote"):
                picked = ("damaged", damaged_items[0].get("value"), damaged_items[0]["quote"])
        elif cited_field == "text" and fts_terms:
            snippet = extract_verbatim_snippet(row["raw_text"], fts_terms)
            if snippet:
                picked = ("text", ", ".join(fts_terms), snippet)

        if picked is None:
            if row["event_type_quote"]:
                picked = ("event_type", row["event_type"], row["event_type_quote"])
            else:
                snippet = extract_verbatim_snippet(row["raw_text"], fts_terms)
                if snippet:
                    picked = ("text", None, snippet)

        if picked is not None:
            f_name, val, quote = picked
            citations.append(
                Citation(
                    report_id=rid,
                    field=f_name,
                    value=val,
                    quote=quote,
                    state=row["state"],
                    county=row["county"],
                    date=row["date"],
                )
            )
            quotes_by_report.setdefault(rid, []).append(quote)

    serialized = [
        serialize_report_row(r, matched_quotes=quotes_by_report.get(r["id"], []))
        for r in ordered_rows
    ]
    return citations, serialized, ordered_rows


class StormDeskADKService:
    """Manages Google ADK Runners + shared InMemorySessionService across providers/models."""

    def __init__(self, model: str | None = None, provider: str | None = None) -> None:
        self.default_provider = (provider or os.getenv("LLM_PROVIDER", "gemini")).strip().lower()
        self.model = resolve_agent_model(model, provider=self.default_provider)
        self.session_service = InMemorySessionService()
        self._runners: dict[tuple[str, str], Runner] = {}

    def _get_runner(self, provider: str, model: str) -> Runner:
        key = (provider, model)
        runner = self._runners.get(key)
        if runner is None:
            agent = create_storm_desk_agent(model=model, provider=provider)
            runner = Runner(
                agent=agent,
                app_name=APP_NAME,
                session_service=self.session_service,
            )
            self._runners[key] = runner
        return runner

    async def ensure_session(self, session_id: str) -> str:
        existing = await self.session_service.get_session(
            app_name=APP_NAME,
            user_id=DEFAULT_USER_ID,
            session_id=session_id,
        )
        if existing is None:
            await self.session_service.create_session(
                app_name=APP_NAME,
                user_id=DEFAULT_USER_ID,
                session_id=session_id,
            )
        return session_id

    async def delete_session(self, session_id: str) -> None:
        try:
            await self.session_service.delete_session(
                app_name=APP_NAME,
                user_id=DEFAULT_USER_ID,
                session_id=session_id,
            )
        except Exception:
            pass

    async def ask(
        self,
        db_path: Path,
        question: str,
        session_id: str | None = None,
        stateless: bool = False,
        provider: str | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        q = question.strip()
        active_provider = (provider or self.default_provider or "gemini").strip().lower()
        active_model = resolve_agent_model(model, provider=active_provider)
        sid = (
            f"oneshot-{uuid.uuid4().hex[:12]}"
            if stateless
            else ((session_id or "").strip() or f"chat-{uuid.uuid4().hex[:12]}")
        )
        public_sid = None if stateless else sid
        engine_tag = "adk:single-query" if stateless else "adk:chat"

        if not q:
            return AskResponse(
                question=q,
                answer="Please enter a question about the NOAA US storm reports.",
                mode="unanswerable",
                not_in_data=True,
                planner_used="guardrail",
                session_id=public_sid,
            ).model_dump(mode="json")

        for pattern, reason in _UNANSWERABLE_PATTERNS:
            if pattern.search(q):
                return AskResponse(
                    question=q,
                    answer=f"Not in the data. {reason}",
                    mode="unanswerable",
                    not_in_data=True,
                    planner_used=f"{engine_tag}:guardrail ({active_provider}/{active_model})",
                    session_id=public_sid,
                ).model_dump(mode="json")

        if active_provider == "gemini" and not (
            os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()
        ):
            raise RuntimeError("GEMINI_API_KEY is not configured for Gemini.")
        if active_provider == "groq" and not os.getenv("GROQ_API_KEY", "").strip():
            raise RuntimeError("GROQ_API_KEY is not configured for Groq.")

        runner = self._get_runner(active_provider, active_model)
        await self.ensure_session(sid)

        endpoint_hint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{active_model}"
            if active_provider == "gemini"
            else ("https://api.groq.com/openai/v1/chat/completions" if active_provider == "groq" else "ollama:/v1/chat/completions")
        )
        logger.info(
            "[ADK -> OUT] provider=%s model=%s endpoint=%s session=%s",
            active_provider,
            active_model,
            endpoint_hint,
            public_sid or "stateless",
        )

        turn_ctx = _TurnContext(db_path=db_path)
        token = _turn_ctx_var.set(turn_ctx)
        t0 = time.perf_counter()
        final_text = ""

        try:
            user_content = types.Content(
                role="user",
                parts=[types.Part.from_text(text=q)],
            )
            async for event in runner.run_async(
                user_id=DEFAULT_USER_ID,
                session_id=sid,
                new_message=user_content,
            ):
                if event.is_final_response() and event.content and event.content.parts:
                    text_parts = [
                        p.text
                        for p in event.content.parts
                        if getattr(p, "text", None) and not getattr(p, "thought", False)
                    ]
                    if text_parts:
                        final_text = "\n".join(text_parts).strip()
        finally:
            _turn_ctx_var.reset(token)
            if stateless:
                await self.delete_session(sid)

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        logger.info(
            "[ADK <- DONE] provider=%s model=%s tool_calls=%d elapsed=%.1fms",
            active_provider,
            active_model,
            len(turn_ctx.tool_calls),
            elapsed_ms,
        )

        if not final_text:
            final_text = (
                "Not in the data: the agent could not produce a grounded response for that question."
            )
            turn_ctx.not_in_data = True

        if turn_ctx.not_in_data:
            report_ids: list[str] = []
        elif turn_ctx.selection_called:
            report_ids = turn_ctx.selected_report_ids
        else:
            mentioned = list(dict.fromkeys(REPORT_ID_RE.findall(final_text)))
            report_ids = mentioned if mentioned else turn_ctx.observed_report_ids

        cited_field = _infer_cited_field(turn_ctx)
        citations, serialized, ordered_rows = _build_grounding_from_sqlite(
            db_path=db_path,
            report_ids=report_ids,
            cited_field=cited_field,
            fts_terms=turn_ctx.fts_terms,
        )

        is_not_in_data = turn_ctx.not_in_data or final_text.lower().startswith("not in the data")
        if is_not_in_data:
            mode: Any = "unanswerable"
        elif turn_ctx.used_fts and not turn_ctx.used_sql_aggregate:
            mode = "retrieval"
        else:
            mode = "analytical"

        trace_payload = {
            "engine": "adk",
            "stateless": stateless,
            "provider": active_provider,
            "model": active_model,
            "session_id": public_sid,
            "elapsed_ms": elapsed_ms,
            "cited_field": cited_field,
            "tool_calls": turn_ctx.tool_calls,
        }

        return AskResponse(
            question=q,
            answer=final_text,
            mode=mode,
            not_in_data=is_not_in_data,
            planner_used=f"{engine_tag}:{active_provider} ({active_model})",
            session_id=public_sid,
            query_plan=trace_payload,
            sources=citations,
            reports=serialized,
            map_stats=map_stats_from_rows(ordered_rows),
            stats={
                "tool_call_count": len(turn_ctx.tool_calls),
                "elapsed_ms": elapsed_ms,
                "matching_count": len(ordered_rows),
            },
        ).model_dump(mode="json")
