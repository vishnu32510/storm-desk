"""Native direct tool-calling Q&A loop (zero agent-framework overhead).

Powers the stateless **Single Query** (`engine="planner"`) mode using raw `httpx`
calls directly against:
- Gemini REST API (`:generateContent` with `functionDeclarations` + `x-goog-api-key`)
- Groq / local Ollama OpenAI-compatible API (`/v1/chat/completions` with `tools`)

Shares the exact same 3 sandboxed read-only SQLite/FTS5 tools (`run_readonly_sql`,
`search_reports_fts`, `select_citations`), system instructions, refusal guardrails,
and deterministic SQLite quote/table/map grounder as `ADK Chat`, without session
memory or Google ADK Runner overhead.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from adk_app.storm_desk_agent.prompts import ADK_SYSTEM_INSTRUCTION
from adk_app.storm_desk_agent.providers import (
    _default_gemini_model,
    _default_groq_model,
    _default_ollama_model,
    _ollama_base_url,
    _retry_wait_seconds,
)
from adk_app.storm_desk_agent.tools import (
    REPORT_ID_RE,
    TurnContext,
    run_readonly_sql,
    search_reports_fts,
    select_citations,
    turn_ctx_var,
)
from backend.planner import _UNANSWERABLE_PATTERNS
from backend.qa.adk_agent import _build_grounding_from_sqlite, _infer_cited_field
from backend.qa.models import AskResponse, map_stats_from_rows

MAX_TOOL_STEPS = 5
logger = logging.getLogger("storm_desk.direct")

# Tool schemas shared across Gemini functionDeclarations & OpenAI-compatible tools
_TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "run_readonly_sql",
        "description": (
            "Execute a read-only SQLite SELECT or WITH query over `reports`, "
            "`report_damaged`, and `reports_fts`. Use for counts, sums, averages, "
            "maximums, minimums, breakdowns, NULL checks, and state/date filters."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "sql": {
                    "type": "string",
                    "description": "A single read-only SQLite SELECT or WITH statement.",
                }
            },
            "required": ["sql"],
        },
    },
    {
        "name": "search_reports_fts",
        "description": (
            "Run deterministic SQLite FTS5 full-text search across report narratives "
            "and summaries for keyword/phrase queries."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "terms": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Single root keywords (e.g. ['tree', 'house'] with match_mode='all'). "
                        "Prefer single words over long phrases; FTS5 automatically stems plurals."
                    ),
                },
                "match_mode": {
                    "type": "string",
                    "enum": ["all", "any"],
                    "description": "'all' (AND) or 'any' (OR).",
                },
                "state": {
                    "type": "string",
                    "description": "Optional full US state name filter, or empty string.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max matching reports to return (1..50).",
                },
            },
            "required": ["terms"],
        },
    },
    {
        "name": "select_citations",
        "description": (
            "Register the exact matching report IDs and evidence field to highlight "
            "in the UI table, map, and verbatim quote chips."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "report_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Ordered list of exact report IDs (e.g. ['SD-0106']).",
                },
                "cited_field": {
                    "type": "string",
                    "enum": [
                        "auto",
                        "deaths",
                        "injuries",
                        "property_damage_usd",
                        "hail_size_in",
                        "wind_speed_mph",
                        "tornado_rating",
                        "event_type",
                        "damaged",
                        "text",
                    ],
                },
                "not_in_data": {
                    "type": "boolean",
                    "description": "True if unanswerable or 0 matches.",
                },
            },
            "required": ["report_ids"],
        },
    },
]


def _dispatch_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "run_readonly_sql":
        return run_readonly_sql(sql=str(args.get("sql", "")))
    if name == "search_reports_fts":
        return search_reports_fts(
            terms=list(args.get("terms") or []),
            match_mode=str(args.get("match_mode", "all")),
            state=str(args.get("state", "")),
            limit=int(args.get("limit", 25)),
        )
    if name == "select_citations":
        return select_citations(
            report_ids=list(args.get("report_ids") or []),
            cited_field=str(args.get("cited_field", "auto")),
            not_in_data=bool(args.get("not_in_data", False)),
        )
    return {"ok": False, "error": f"Unknown tool: {name}"}


def _resolve_model(provider: str, model: str | None) -> str:
    if model and model.strip():
        return model.strip()
    if provider == "groq":
        return _default_groq_model()
    if provider == "ollama":
        return _default_ollama_model()
    return _default_gemini_model()


def _gemini_schema(spec: dict[str, Any]) -> dict[str, Any]:
    """Convert lowercase JSON Schema types to Gemini REST Schema uppercase types."""
    out: dict[str, Any] = {}
    if "type" in spec:
        out["type"] = str(spec["type"]).upper()
    if "description" in spec:
        out["description"] = spec["description"]
    if "enum" in spec:
        out["enum"] = list(spec["enum"])
    if "items" in spec:
        out["items"] = _gemini_schema(spec["items"])
    if "properties" in spec:
        out["properties"] = {k: _gemini_schema(v) for k, v in spec["properties"].items()}
    if "required" in spec:
        out["required"] = list(spec["required"])
    return out


async def _run_gemini_direct_loop(model: str, question: str) -> str:
    api_key = os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    gemini_tools = [
        {
            "functionDeclarations": [
                {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": _gemini_schema(t["parameters"]),
                }
                for t in _TOOL_SPECS
            ]
        }
    ]

    contents: list[dict[str, Any]] = [{"role": "user", "parts": [{"text": question}]}]
    final_text = ""

    async with httpx.AsyncClient(timeout=45.0) as client:
        for step in range(1, MAX_TOOL_STEPS + 1):
            payload = {
                "system_instruction": {"parts": [{"text": ADK_SYSTEM_INSTRUCTION}]},
                "contents": contents,
                "tools": gemini_tools,
                "generationConfig": {"temperature": 0.0},
            }
            data: dict[str, Any] = {}
            for attempt in range(4):
                t_req = time.perf_counter()
                logger.info(
                    "[LLM -> HTTP] via=direct provider=gemini model=%s endpoint=%s step=%d attempt=%d",
                    model,
                    url,
                    step,
                    attempt + 1,
                )
                resp = await client.post(url, headers=headers, json=payload)
                req_ms = round((time.perf_counter() - t_req) * 1000, 1)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                    wait_s = _retry_wait_seconds(resp, attempt)
                    logger.warning(
                        "[LLM !! RETRY] via=direct provider=gemini model=%s status=%d wait=%.1fs",
                        model,
                        resp.status_code,
                        wait_s,
                    )
                    await asyncio.sleep(wait_s)
                    continue
                resp.raise_for_status()
                data = resp.json()
                cands = data.get("candidates") or []
                pts = (cands[0].get("content") or {}).get("parts") or [] if cands else []
                fn_cnt = sum(1 for p in pts if "functionCall" in p)
                logger.info(
                    "[LLM <- HTTP] via=direct provider=gemini model=%s status=%d tool_calls=%d duration=%.1fms",
                    model,
                    resp.status_code,
                    fn_cnt,
                    req_ms,
                )
                break

            candidates = data.get("candidates") or []
            if not candidates:
                break
            model_content = candidates[0].get("content") or {}
            parts = model_content.get("parts") or []
            contents.append({"role": "model", "parts": parts})

            fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]
            if not fn_calls:
                text_parts = [p["text"] for p in parts if "text" in p and not p.get("thought")]
                final_text = "\n".join(text_parts).strip()
                break

            response_parts: list[dict[str, Any]] = []
            for fc in fn_calls:
                fn_name = str(fc.get("name", ""))
                fn_args = fc.get("args") or {}
                tool_result = _dispatch_tool(fn_name, fn_args)
                response_parts.append(
                    {
                        "functionResponse": {
                            "name": fn_name,
                            "response": tool_result,
                        }
                    }
                )
            contents.append({"role": "user", "parts": response_parts})

    return final_text


async def _run_openai_compat_direct_loop(provider: str, model: str, question: str) -> str:
    if provider == "groq":
        api_key = os.getenv("GROQ_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("GROQ_API_KEY is not configured.")
        url = "https://api.groq.com/openai/v1/chat/completions"
        timeout_s = 45.0
    elif provider == "ollama":
        api_key = "ollama"
        url = f"{_ollama_base_url()}/v1/chat/completions"
        timeout_s = 90.0
    else:
        raise ValueError(f"Unsupported direct provider: {provider!r}")

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    openai_tools = [{"type": "function", "function": t} for t in _TOOL_SPECS]
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": ADK_SYSTEM_INSTRUCTION},
        {"role": "user", "content": question},
    ]
    final_text = ""

    async with httpx.AsyncClient(timeout=timeout_s) as client:
        for step in range(1, MAX_TOOL_STEPS + 1):
            payload = {
                "model": model,
                "messages": messages,
                "tools": openai_tools,
                "tool_choice": "auto",
                "temperature": 0.0,
            }
            data: dict[str, Any] = {}
            for attempt in range(4):
                t_req = time.perf_counter()
                logger.info(
                    "[LLM -> HTTP] via=direct provider=%s model=%s endpoint=%s step=%d attempt=%d",
                    provider,
                    model,
                    url,
                    step,
                    attempt + 1,
                )
                resp = await client.post(url, headers=headers, json=payload)
                req_ms = round((time.perf_counter() - t_req) * 1000, 1)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                    wait_s = _retry_wait_seconds(resp, attempt)
                    logger.warning(
                        "[LLM !! RETRY] via=direct provider=%s model=%s status=%d wait=%.1fs",
                        provider,
                        model,
                        resp.status_code,
                        wait_s,
                    )
                    await asyncio.sleep(wait_s)
                    continue
                resp.raise_for_status()
                data = resp.json()
                tc_cnt = len(((data.get("choices") or [{}])[0]).get("message", {}).get("tool_calls") or [])
                logger.info(
                    "[LLM <- HTTP] via=direct provider=%s model=%s status=%d tool_calls=%d duration=%.1fms",
                    provider,
                    model,
                    resp.status_code,
                    tc_cnt,
                    req_ms,
                )
                break

            msg = ((data.get("choices") or [{}])[0]).get("message") or {}
            tool_calls = msg.get("tool_calls") or []
            messages.append(msg)

            if not tool_calls:
                final_text = str(msg.get("content") or "").strip()
                break

            for tc in tool_calls:
                fn = tc.get("function") or {}
                fn_name = str(fn.get("name", ""))
                raw_args = fn.get("arguments", "{}")
                try:
                    parsed_args = (
                        json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args or {})
                    )
                except json.JSONDecodeError:
                    parsed_args = {}
                tool_result = _dispatch_tool(fn_name, parsed_args)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.get("id") or f"call_{uuid.uuid4().hex[:10]}",
                        "name": fn_name,
                        "content": json.dumps(tool_result, ensure_ascii=False),
                    }
                )

    return final_text


async def answer_question_direct(
    db_path: Path,
    question: str,
    *,
    provider: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """Run stateless single-query Q&A using a native direct LLM tool-calling loop (no ADK)."""
    q = question.strip()
    active_provider = (provider or os.getenv("LLM_PROVIDER", "gemini")).strip().lower()
    active_model = _resolve_model(active_provider, model)

    if not q:
        return AskResponse(
            question=q,
            answer="Please enter a question about the NOAA US storm reports.",
            mode="unanswerable",
            not_in_data=True,
            planner_used="guardrail",
            session_id=None,
        ).model_dump(mode="json")

    for pattern, reason in _UNANSWERABLE_PATTERNS:
        if pattern.search(q):
            return AskResponse(
                question=q,
                answer=f"Not in the data. {reason}",
                mode="unanswerable",
                not_in_data=True,
                planner_used=f"direct:guardrail ({active_provider}/{active_model})",
                session_id=None,
            ).model_dump(mode="json")

    turn_ctx = TurnContext(db_path=db_path)
    token = turn_ctx_var.set(turn_ctx)
    t0 = time.perf_counter()
    try:
        if active_provider == "gemini":
            final_text = await _run_gemini_direct_loop(active_model, q)
        else:
            final_text = await _run_openai_compat_direct_loop(active_provider, active_model, q)
    finally:
        turn_ctx_var.reset(token)

    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    logger.info(
        "[DIRECT <- DONE] provider=%s model=%s tool_calls=%d elapsed=%.1fms",
        active_provider,
        active_model,
        len(turn_ctx.tool_calls),
        elapsed_ms,
    )

    if not final_text:
        final_text = (
            "Not in the data: the model could not produce a grounded response for that question."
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
        "engine": "direct",
        "stateless": True,
        "provider": active_provider,
        "model": active_model,
        "elapsed_ms": elapsed_ms,
        "cited_field": cited_field,
        "tool_calls": turn_ctx.tool_calls,
    }

    return AskResponse(
        question=q,
        answer=final_text,
        mode=mode,
        not_in_data=is_not_in_data,
        planner_used=f"direct:{active_provider} ({active_model})",
        session_id=None,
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
