"""Read-only SQLite + FTS5 tools for the Storm Desk Google ADK agent.

Works both:
- Inside FastAPI (`StormDeskADKService`), where a per-turn `_TurnContext` is bound via
  `contextvars.ContextVar` to capture exact SQL traces and deterministic UI citations.
- Standalone in Google's `adk web` / `adk run` CLI, automatically resolving `storm_desk.db`
  at the repository root (initializing it on demand if missing).
"""

from __future__ import annotations

import contextvars
import os
import re
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.db import init_db
from backend.qa.citations import extract_verbatim_snippet
from backend.qa.sql import build_fts_query
from extraction.extract import _redact_secrets

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_DB_PATH = Path(os.getenv("STORM_DB_PATH", PROJECT_ROOT / "data/db/storm_desk.db"))

MAX_SQL_ROWS_FOR_LLM = 50
MAX_OBSERVED_IDS = 1000
MAX_SQL_VM_OPS = 250_000
REPORT_ID_RE = re.compile(r"\b[A-Z]{2,6}-\d{1,8}\b")

_ALLOWED_SQLITE_ACTIONS: frozenset[int] = frozenset(
    action
    for action in (
        getattr(sqlite3, "SQLITE_SELECT", None),
        getattr(sqlite3, "SQLITE_READ", None),
        getattr(sqlite3, "SQLITE_FUNCTION", None),
        getattr(sqlite3, "SQLITE_RECURSIVE", None),
    )
    if action is not None
)

_VALID_CITED_FIELDS: frozenset[str] = frozenset(
    {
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
    }
)


@dataclass
class TurnContext:
    db_path: Path
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    observed_report_ids: list[str] = field(default_factory=list)
    selected_report_ids: list[str] = field(default_factory=list)
    cited_field: str = "auto"
    fts_terms: list[str] = field(default_factory=list)
    used_fts: bool = False
    used_sql_aggregate: bool = False
    not_in_data: bool = False
    selection_called: bool = False


turn_ctx_var: contextvars.ContextVar[TurnContext | None] = contextvars.ContextVar(
    "storm_desk_adk_turn_ctx", default=None
)


def _get_or_default_ctx() -> TurnContext:
    """Return the active FastAPI turn context, or a standalone context for `adk web`."""
    ctx = turn_ctx_var.get()
    if ctx is not None:
        return ctx
    db_path = Path(os.getenv("STORM_DB_PATH", DEFAULT_DB_PATH))
    if not db_path.exists():
        init_db(
            csv_path=Path(os.getenv("STORM_CSV_PATH", PROJECT_ROOT / "data/source/storm_reports.csv")),
            jsonl_path=Path(os.getenv("STORM_JSONL_PATH", PROJECT_ROOT / "data/out/records.jsonl")),
            db_path=db_path,
            metrics_path=Path(
                os.getenv("STORM_METRICS_PATH", PROJECT_ROOT / "data/metrics/extraction_runs.jsonl")
            ),
        )
    return TurnContext(db_path=db_path)


def _readonly_authorizer(
    action: int,
    arg1: str | None,
    arg2: str | None,
    dbname: str | None,
    source: str | None,
) -> int:
    if action in _ALLOWED_SQLITE_ACTIONS:
        return sqlite3.SQLITE_OK
    # SQLite FTS5 internally checks read-only PRAGMA data_version on MATCH queries
    if action == sqlite3.SQLITE_PRAGMA and arg1 == "data_version" and arg2 is None:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _strip_sql_comments(sql: str) -> str:
    no_block = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    no_line = re.sub(r"--[^\n]*", " ", no_block)
    return no_line.strip()


def validate_readonly_sql(sql: str) -> str:
    """Validate that `sql` is a single read-only SELECT/WITH statement."""
    cleaned = sql.strip()
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].strip()
    if not cleaned:
        raise ValueError("SQL query is empty.")
    normalized = _strip_sql_comments(cleaned)
    if ";" in normalized:
        raise ValueError("Only a single SQL statement is allowed per tool call.")
    first_word = normalized.split(None, 1)[0].upper() if normalized else ""
    if first_word not in ("SELECT", "WITH"):
        raise ValueError("Only read-only SELECT / WITH queries are permitted.")
    forbidden = re.search(
        r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|DETACH|PRAGMA|VACUUM|REINDEX)\b",
        normalized,
        re.IGNORECASE,
    )
    if forbidden:
        raise ValueError(f"Forbidden SQL keyword: {forbidden.group(1).upper()}")
    return cleaned


def open_readonly_connection(db_path: Path) -> sqlite3.Connection:
    """Open SQLite strictly in read-only mode with C-level authorizer + op-count limit."""
    resolved = db_path.resolve()
    conn = sqlite3.connect(f"file:{resolved}?mode=ro", uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.set_authorizer(_readonly_authorizer)

    ops = 0

    def _progress() -> int:
        nonlocal ops
        ops += 10_000
        return 1 if ops > MAX_SQL_VM_OPS else 0

    conn.set_progress_handler(_progress, 10_000)
    return conn


def _execute_readonly_sql(
    db_path: Path, sql: str
) -> tuple[list[str], list[dict[str, Any]], list[str], bool]:
    """Run validated read-only SQL and return `(columns, rows_for_llm, observed_ids, truncated)`."""
    cleaned = validate_readonly_sql(sql)
    conn = open_readonly_connection(db_path)
    try:
        cursor = conn.execute(cleaned)
        columns = [desc[0] for desc in (cursor.description or [])]
        raw_rows = cursor.fetchmany(MAX_OBSERVED_IDS + 1)
    finally:
        conn.close()

    truncated = len(raw_rows) > MAX_SQL_ROWS_FOR_LLM
    observed_ids: list[str] = []
    seen_ids: set[str] = set()
    rows_for_llm: list[dict[str, Any]] = []

    for idx, row in enumerate(raw_rows[:MAX_OBSERVED_IDS]):
        row_dict = {col: row[col] for col in columns}
        for col in ("id", "report_id"):
            val = row_dict.get(col)
            if isinstance(val, str) and REPORT_ID_RE.fullmatch(val) and val not in seen_ids:
                seen_ids.add(val)
                observed_ids.append(val)
        if idx < MAX_SQL_ROWS_FOR_LLM:
            if isinstance(row_dict.get("raw_text"), str) and len(row_dict["raw_text"]) > 400:
                row_dict["raw_text"] = row_dict["raw_text"][:400] + "…"
            rows_for_llm.append(row_dict)

    return columns, rows_for_llm, observed_ids, truncated


def run_readonly_sql(sql: str) -> dict[str, Any]:
    """Execute a read-only SQLite SELECT query over the Storm Desk database.

    Use this tool for all counts, sums, averages, maximums, minimums, breakdowns,
    NULL checks (e.g., `event_type IS NULL`, `lat IS NULL`), comparisons, date/state
    filters, and looking up specific report fields.

    Args:
        sql: A single read-only SQLite SELECT or WITH statement.

    Returns:
        A dict with `ok`, `columns`, `row_count`, `truncated`, and `rows` (or `error`).
    """
    ctx = _get_or_default_ctx()
    t0 = time.perf_counter()
    try:
        columns, rows_for_llm, observed_ids, truncated = _execute_readonly_sql(ctx.db_path, sql)
        duration_ms = round((time.perf_counter() - t0) * 1000, 1)
        if re.search(r"\b(COUNT|SUM|AVG|MIN|MAX|GROUP\s+BY)\b", sql, re.IGNORECASE):
            ctx.used_sql_aggregate = True
        if observed_ids:
            ctx.observed_report_ids = observed_ids
        ctx.tool_calls.append(
            {
                "tool": "run_readonly_sql",
                "sql": sql.strip(),
                "ok": True,
                "row_count": len(rows_for_llm),
                "observed_ids_count": len(observed_ids),
                "duration_ms": duration_ms,
            }
        )
        return {
            "ok": True,
            "columns": columns,
            "row_count": len(rows_for_llm),
            "truncated": truncated,
            "rows": rows_for_llm,
        }
    except Exception as exc:
        duration_ms = round((time.perf_counter() - t0) * 1000, 1)
        err = _redact_secrets(str(exc))
        ctx.tool_calls.append(
            {
                "tool": "run_readonly_sql",
                "sql": sql.strip(),
                "ok": False,
                "error": err,
                "duration_ms": duration_ms,
            }
        )
        return {"ok": False, "error": err}


def search_reports_fts(
    terms: list[str],
    match_mode: str = "all",
    state: str = "",
    limit: int = 25,
) -> dict[str, Any]:
    """Run deterministic SQLite FTS5 full-text search across report narratives and summaries.

    Use this tool for narrative / keyword search questions such as "show me reports
    where trees fell onto houses or vehicles" or "which reports mention power outages".

    Args:
        terms: Non-empty list of single root keywords (e.g., ["tree", "house"] — prefer single words over long phrases; FTS5 automatically stems plurals).
        match_mode: "all" (AND across terms) or "any" (OR across terms).
        state: Optional full US state name filter (e.g., "Texas"), or "" for all states.
        limit: Max number of matching reports to return (1..50).

    Returns:
        A dict with matching report IDs, metadata, and verbatim text snippets.
    """
    ctx = _get_or_default_ctx()
    t0 = time.perf_counter()
    mode = "any" if str(match_mode).lower().strip() == "any" else "all"
    clamped_limit = max(1, min(int(limit or 25), 50))
    fts_query = build_fts_query(terms, mode)
    if not fts_query:
        return {"ok": False, "error": "Provide at least one non-empty search term."}

    def _run_fts(query_str: str) -> list[sqlite3.Row]:
        clauses = ["reports_fts MATCH ?"]
        params: list[Any] = [query_str]
        if state and state.strip():
            clauses.append("LOWER(r.state) = LOWER(?)")
            params.append(state.strip())
        sql = (
            "SELECT r.id, r.state, r.county, r.date, r.event_type, r.deaths, r.injuries, "
            "r.property_damage_usd, r.hail_size_in, r.wind_speed_mph, r.tornado_rating, r.raw_text "
            "FROM reports r JOIN reports_fts fts ON fts.id = r.id "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY bm25(reports_fts), r.date DESC, r.id ASC LIMIT ?"
        )
        conn = open_readonly_connection(ctx.db_path)
        try:
            return conn.execute(sql, [*params, clamped_limit]).fetchall()
        finally:
            conn.close()

    try:
        rows = _run_fts(fts_query)
        # If multi-word exact phrases returned 0 rows (e.g. "tree fell house" missing "onto"),
        # relax each phrase to token-AND groups: ("tree"* AND "fell"* AND "house"*)
        if not rows and any(" " in t.strip() for t in terms):
            groups: list[str] = []
            for t in terms:
                words = [w for w in re.findall(r"[a-zA-Z0-9]+", t) if len(w) >= 2]
                if words:
                    groups.append("(" + " AND ".join(f'"{w}"*' for w in words) + ")")
            if groups:
                relaxed_query = (" OR " if mode == "any" else " AND ").join(groups)
                rows = _run_fts(relaxed_query)
                if rows:
                    fts_query = relaxed_query
    except Exception as exc:
        err = _redact_secrets(str(exc))
        ctx.tool_calls.append(
            {
                "tool": "search_reports_fts",
                "terms": terms,
                "match_mode": mode,
                "state": state,
                "ok": False,
                "error": err,
                "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
            }
        )
        return {"ok": False, "error": err}

    snippet_terms = [w for t in terms for w in re.findall(r"[a-zA-Z0-9]+", t) if len(w) >= 2] or list(terms)
    results: list[dict[str, Any]] = []
    observed_ids: list[str] = []
    for r in rows:
        observed_ids.append(r["id"])
        results.append(
            {
                "id": r["id"],
                "state": r["state"],
                "county": r["county"],
                "date": r["date"],
                "event_type": r["event_type"],
                "deaths": r["deaths"],
                "injuries": r["injuries"],
                "property_damage_usd": r["property_damage_usd"],
                "snippet": extract_verbatim_snippet(r["raw_text"], snippet_terms),
            }
        )

    ctx.used_fts = True
    ctx.fts_terms = snippet_terms
    ctx.observed_report_ids = observed_ids
    ctx.tool_calls.append(
        {
            "tool": "search_reports_fts",
            "terms": terms,
            "match_mode": mode,
            "state": state or None,
            "fts_query": fts_query,
            "ok": True,
            "row_count": len(results),
            "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
        }
    )
    return {
        "ok": True,
        "fts_query": fts_query,
        "match_count": len(results),
        "matches": results,
    }


def select_citations(
    report_ids: list[str],
    cited_field: str = "auto",
    not_in_data: bool = False,
) -> dict[str, Any]:
    """Register the exact matching report IDs and evidence field to display in the UI.

    ALWAYS call this once you know which storm reports support your answer so the UI
    updates the Matching Reports table, Leaflet map pins, and verbatim source quotes.
    For "highest / biggest / deadliest" questions, pass ONLY the winning/tied report ID(s).
    For unanswerable questions or 0 matches, pass `report_ids=[]` and `not_in_data=True`.

    Args:
        report_ids: Ordered list of exact report IDs (e.g., ["SD-0106"] or ["SD-0091"]).
        cited_field: Primary evidence field to quote — one of:
            "auto", "deaths", "injuries", "property_damage_usd", "hail_size_in",
            "wind_speed_mph", "tornado_rating", "event_type", "damaged", "text".
        not_in_data: Set True if the dataset cannot answer the question or has 0 matches.

    Returns:
        Confirmation dict.
    """
    ctx = _get_or_default_ctx()
    clean_ids: list[str] = []
    seen: set[str] = set()
    for raw_id in report_ids or []:
        s = str(raw_id).strip().upper()
        if REPORT_ID_RE.fullmatch(s) and s not in seen:
            seen.add(s)
            clean_ids.append(s)

    field_clean = str(cited_field or "auto").strip().lower()
    if field_clean not in _VALID_CITED_FIELDS:
        field_clean = "auto"

    ctx.selected_report_ids = clean_ids
    ctx.cited_field = field_clean
    ctx.not_in_data = bool(not_in_data)
    ctx.selection_called = True
    ctx.tool_calls.append(
        {
            "tool": "select_citations",
            "report_ids_count": len(clean_ids),
            "cited_field": field_clean,
            "not_in_data": bool(not_in_data),
        }
    )
    return {
        "ok": True,
        "selected_count": len(clean_ids),
        "cited_field": field_clean,
        "not_in_data": bool(not_in_data),
    }
