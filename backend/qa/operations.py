"""Modular deterministic operations registered in an explicit lookup table.

Each analytical operation computes aggregates directly in SQLite (never in Python loops
and never via LLM arithmetic), fetches only the top rows needed for display & citations,
and appends a partial-extraction notice whenever `records.jsonl` has fewer than 300 rows.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any, Callable

from backend.db import serialize_report_row
from backend.planner import QueryPlan
from backend.qa.citations import collect_citations
from backend.qa.models import ExecutionResult, empty_result, map_stats_from_rows
from backend.qa.sql import (
    METRIC_COLUMN_MAP,
    ReportQuery,
    describe_scope,
    format_metric_value,
)


@dataclass(frozen=True)
class OperationContext:
    conn: sqlite3.Connection
    plan: QueryPlan
    query: ReportQuery
    metric: str
    col: str
    label: str
    scope: str
    coverage_note: str


OperationHandler = Callable[[OperationContext], ExecutionResult]


def partial_coverage_note(db_stats: dict[str, Any], plan: QueryPlan) -> str:
    """Explain clearly when structured results cover only a subset of the 300 reports."""
    extracted = int(db_stats.get("extracted_reports") or 0)
    total = int(db_stats.get("total_reports") or 0)
    if plan.uses_extracted_fields() and 0 < extracted < total:
        return f" (Note: computed across {extracted} of {total} extracted records in records.jsonl so far.)"
    return ""


def _serialize_with_citations(
    rows: list[sqlite3.Row],
    metric: str | None,
    plan: QueryPlan,
) -> tuple[list[Any], list[dict[str, Any]]]:
    citations, quotes_by_report = collect_citations(rows, metric=metric, filters=plan.filters)
    serialized = [serialize_report_row(r, quotes_by_report.get(r["id"])) for r in rows]
    return citations, serialized


def _op_count(ctx: OperationContext) -> ExecutionResult:
    agg = ctx.query.aggregate()
    if agg.count == 0:
        if ctx.metric == "reports":
            return empty_result(
                f"0 storm reports matched {ctx.scope}.{ctx.coverage_note}",
                not_in_data=False,
                stats={"count": 0},
            )
        return empty_result(
            f"Not in the data: no storm reports explicitly state {ctx.label} {ctx.scope}.{ctx.coverage_note}",
            stats={"matching_count": 0},
        )

    order_sql = f"ORDER BY r.{ctx.col} DESC, r.id ASC" if ctx.metric != "reports" else "ORDER BY r.date DESC, r.id ASC"
    rows = ctx.query.fetch_rows(order_sql, limit=100)
    citations, serialized = _serialize_with_citations(rows, ctx.metric, ctx.plan)
    answer = (
        f"There {'is' if agg.count == 1 else 'are'} {agg.count} storm "
        f"report{'s' if agg.count != 1 else ''} {ctx.scope}.{ctx.coverage_note}"
    )
    return ExecutionResult(
        answer=answer,
        sources=citations,
        reports=serialized,
        map_stats=agg.map_stats,
        stats={"count": agg.count},
    )


def _op_sum(ctx: OperationContext) -> ExecutionResult:
    agg = ctx.query.aggregate(ctx.col)
    if agg.count == 0 or agg.total is None:
        return empty_result(
            f"Not in the data: no storm reports explicitly state {ctx.label} {ctx.scope}.{ctx.coverage_note}",
            stats={"matching_count": 0},
        )

    rows = ctx.query.fetch_rows(f"ORDER BY r.{ctx.col} DESC, r.id ASC", limit=100)
    citations, serialized = _serialize_with_citations(rows, ctx.metric, ctx.plan)
    formatted_total = format_metric_value(ctx.metric, agg.total)
    answer = (
        f"Total {ctx.label} {ctx.scope} is {formatted_total} across {agg.count} "
        f"report{'s' if agg.count != 1 else ''} with explicit figures.{ctx.coverage_note}"
    )
    return ExecutionResult(
        answer=answer,
        sources=citations,
        reports=serialized,
        map_stats=agg.map_stats,
        stats={"sum": agg.total, "count": agg.count},
    )


def _op_sum_and_max(ctx: OperationContext) -> ExecutionResult:
    agg = ctx.query.aggregate(ctx.col)
    if agg.count == 0 or agg.total is None:
        return empty_result(
            f"Not in the data: no storm reports explicitly state {ctx.label} {ctx.scope}.{ctx.coverage_note}",
            stats={"matching_count": 0},
        )

    rows = ctx.query.fetch_rows(f"ORDER BY r.{ctx.col} DESC, r.id ASC", limit=100)
    top_row = rows[0]
    top_val = top_row["tornado_rating"] if ctx.metric == "tornado_rating" else top_row[ctx.col]
    citations, serialized = _serialize_with_citations(rows, ctx.metric, ctx.plan)
    answer = (
        f"Total {ctx.label} {ctx.scope} is {format_metric_value(ctx.metric, agg.total)} across "
        f"{agg.count} report{'s' if agg.count != 1 else ''}. "
        f"The highest single report is {top_row['id']} ({top_row['county']}, {top_row['state']} "
        f"on {top_row['date']}) at {format_metric_value(ctx.metric, top_val)}.{ctx.coverage_note}"
    )
    return ExecutionResult(
        answer=answer,
        sources=citations,
        reports=serialized,
        map_stats=agg.map_stats,
        stats={
            "sum": agg.total,
            "max": top_val,
            "max_report_id": top_row["id"],
            "count": agg.count,
        },
    )


def _op_extreme(ctx: OperationContext, *, direction: str) -> ExecutionResult:
    agg = ctx.query.aggregate(ctx.col)
    extreme_sql_val = agg.max_val if direction == "max" else agg.min_val
    if agg.count == 0 or extreme_sql_val is None:
        return empty_result(
            f"Not in the data: no storm reports explicitly state {ctx.label} {ctx.scope}.{ctx.coverage_note}",
            stats={"matching_count": 0},
        )

    tied = ctx.query.with_clause(f"r.{ctx.col} = ?", extreme_sql_val).fetch_rows(
        "ORDER BY r.id ASC", limit=50
    )
    top_row = tied[0]
    extreme_val = top_row["tornado_rating"] if ctx.metric == "tornado_rating" else top_row[ctx.col]
    word = "Highest" if direction == "max" else "Lowest"
    formatted = format_metric_value(ctx.metric, extreme_val)

    if len(tied) == 1:
        answer = (
            f"{word} {ctx.label} {ctx.scope} is {formatted}, reported in {top_row['id']} "
            f"({top_row['county']}, {top_row['state']} on {top_row['date']}).{ctx.coverage_note}"
        )
    else:
        tied_ids = ", ".join(r["id"] for r in tied[:5])
        answer = (
            f"{word} {ctx.label} {ctx.scope} is {formatted}, tied across {len(tied)} reports: "
            f"{tied_ids}.{ctx.coverage_note}"
        )

    citations, serialized = _serialize_with_citations(tied, ctx.metric, ctx.plan)
    return ExecutionResult(
        answer=answer,
        sources=citations,
        reports=serialized,
        map_stats=map_stats_from_rows(tied),
        stats={
            direction: extreme_val,
            "report_ids": [r["id"] for r in tied],
            "count_with_metric": agg.count,
        },
    )


def _op_avg(ctx: OperationContext) -> ExecutionResult:
    agg = ctx.query.aggregate(ctx.col)
    if agg.count == 0 or agg.avg is None:
        return empty_result(
            f"Not in the data: no storm reports explicitly state {ctx.label} {ctx.scope}.{ctx.coverage_note}",
            stats={"matching_count": 0},
        )

    rows = ctx.query.fetch_rows(f"ORDER BY r.{ctx.col} DESC, r.id ASC", limit=100)
    citations, serialized = _serialize_with_citations(rows, ctx.metric, ctx.plan)
    answer = (
        f"Average {ctx.label} {ctx.scope} is {format_metric_value(ctx.metric, agg.avg)} across "
        f"{agg.count} report{'s' if agg.count != 1 else ''} with explicit figures.{ctx.coverage_note}"
    )
    return ExecutionResult(
        answer=answer,
        sources=citations,
        reports=serialized,
        map_stats=agg.map_stats,
        stats={"avg": agg.avg, "count": agg.count},
    )


def _op_breakdown(ctx: OperationContext) -> ExecutionResult:
    group_by = ctx.plan.group_by
    if not group_by:
        return _op_count(ctx)

    if group_by == "damaged":
        grp_rows = ctx.query.group_by_damaged(ctx.plan.top_n)
        if not grp_rows:
            return empty_result(
                f"Not in the data: no damaged categories were recorded {ctx.scope}.{ctx.coverage_note}"
            )
        summary_bits = ", ".join(f"{r['grp']} ({r['cnt']})" for r in grp_rows[:5])
        rows = ctx.query.fetch_damaged_rows(limit=100)
        citations, serialized = _serialize_with_citations(rows, None, ctx.plan)
        return ExecutionResult(
            answer=f"Top damaged categories {ctx.scope}: {summary_bits}.{ctx.coverage_note}",
            sources=citations,
            reports=serialized,
            map_stats=map_stats_from_rows(rows),
            stats={"breakdown": [dict(r) for r in grp_rows]},
        )

    grp_rows = ctx.query.group_by_column(group_by, ctx.metric, ctx.col, ctx.plan.top_n)
    if not grp_rows:
        return empty_result(
            f"Not in the data: no reports with {ctx.label} by {group_by} were found {ctx.scope}.{ctx.coverage_note}"
        )

    top_grp = grp_rows[0]["grp"]
    formatted_list = ", ".join(
        f"{r['grp']} ({format_metric_value(ctx.metric, r['agg_val'])})" for r in grp_rows[:5]
    )
    top_query = ctx.query.with_clause(f"r.{group_by} = ?", top_grp)
    order_sql = f"ORDER BY r.{ctx.col} DESC, r.id ASC" if ctx.metric != "reports" else "ORDER BY r.date DESC, r.id ASC"
    rows = top_query.fetch_rows(order_sql, limit=50)
    citations, serialized = _serialize_with_citations(rows, ctx.metric, ctx.plan)
    return ExecutionResult(
        answer=(
            f"Top {group_by} by {ctx.label} {ctx.scope}: {formatted_list}. "
            f"Showing reports from {top_grp}.{ctx.coverage_note}"
        ),
        sources=citations,
        reports=serialized,
        map_stats=map_stats_from_rows(rows),
        stats={"breakdown": [dict(r) for r in grp_rows]},
    )


OPERATIONS: dict[str, OperationHandler] = {
    "count": _op_count,
    "sum": _op_sum,
    "sum_and_max": _op_sum_and_max,
    "max": lambda ctx: _op_extreme(ctx, direction="max"),
    "min": lambda ctx: _op_extreme(ctx, direction="min"),
    "avg": _op_avg,
    "breakdown": _op_breakdown,
}


def execute_analytical(
    conn: sqlite3.Connection,
    plan: QueryPlan,
    db_stats: dict[str, Any],
) -> ExecutionResult:
    """Dispatch an analytical QueryPlan to its registered deterministic SQL operation."""
    if plan.uses_extracted_fields() and int(db_stats.get("extracted_reports") or 0) == 0:
        total = int(db_stats.get("total_reports") or 0)
        return empty_result(
            "Not in the data yet: structured fields have not been loaded from records.jsonl "
            f"(0 of {total} reports extracted). Run `uv run python -m extraction.extract` first, then restart or refresh.",
            stats={"extracted_reports": 0},
        )

    metric = plan.metric or "reports"
    op = plan.operation or "count"
    col, _, label = METRIC_COLUMN_MAP[metric]
    extra_clauses = [f"r.{col} IS NOT NULL"] if metric != "reports" else []

    query = ReportQuery(
        conn,
        plan.filters,
        use_fts=bool(plan.filters.text_terms),
        extra_clauses=extra_clauses,
    )
    ctx = OperationContext(
        conn=conn,
        plan=plan,
        query=query,
        metric=metric,
        col=col,
        label=label,
        scope=describe_scope(plan.filters, metric=metric),
        coverage_note=partial_coverage_note(db_stats, plan),
    )
    handler = OPERATIONS.get(op, _op_count)
    return handler(ctx)


def execute_retrieval(
    conn: sqlite3.Connection,
    plan: QueryPlan,
    db_stats: dict[str, Any] | None = None,
) -> ExecutionResult:
    """Run FTS5 + structured-filter retrieval with automatic AND -> OR fallback."""
    filters = plan.filters
    use_fts = bool(filters.text_terms)
    query = ReportQuery(conn, filters, use_fts=use_fts)
    order_sql = "ORDER BY bm25(reports_fts), r.date DESC" if use_fts else "ORDER BY r.date DESC, r.id ASC"
    rows = query.fetch_rows(order_sql, limit=100)

    relaxed_or = False
    if not rows and use_fts and len(filters.text_terms) >= 2 and filters.text_match_mode == "all":
        relaxed_filters = filters.model_copy(update={"text_match_mode": "any"})
        query = ReportQuery(conn, relaxed_filters, use_fts=True)
        rows = query.fetch_rows("ORDER BY bm25(reports_fts), r.date DESC", limit=100)
        relaxed_or = bool(rows)

    scope = describe_scope(filters)
    coverage = partial_coverage_note(db_stats or {}, plan)

    if not rows:
        return empty_result(
            f"Not in the data: no storm reports were found {scope}.{coverage}",
            stats={"matching_count": 0},
        )

    citations, serialized = _serialize_with_citations(rows, None, plan)
    agg = query.aggregate()
    note = " (matched any of the keywords)" if relaxed_or else ""
    top_ids = ", ".join(r["id"] for r in rows[:6])
    more = f" (+{agg.count - 6} more)" if agg.count > 6 else ""

    answer = (
        f"Found {agg.count} matching storm report{'s' if agg.count != 1 else ''} {scope}{note}: "
        f"{top_ids}{more}. Click any source below to inspect the exact quoted text.{coverage}"
    )
    return ExecutionResult(
        answer=answer,
        sources=citations,
        reports=serialized,
        map_stats=agg.map_stats,
        stats={"matching_count": agg.count},
    )
