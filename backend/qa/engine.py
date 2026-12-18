"""Top-level Q&A orchestrator: plan -> deterministic SQL/FTS5 operation -> AskResponse."""

from __future__ import annotations

import sqlite3
from typing import Any

from backend.db import get_db_stats
from backend.planner import plan_question
from backend.qa.models import AskResponse
from backend.qa.operations import execute_analytical, execute_retrieval


def answer_question(
    conn: sqlite3.Connection,
    question: str,
    use_llm: bool = True,
) -> dict[str, Any]:
    """Run the full Q&A pipeline and return a validated JSON-serializable AskResponse dict."""
    q = question.strip()
    if not q:
        return AskResponse(
            question=q,
            answer="Please enter a question about the NOAA US storm reports.",
            mode="unanswerable",
            not_in_data=True,
            planner_used="guardrail",
        ).model_dump(mode="json")

    plan, planner_used = plan_question(q, use_llm=use_llm)

    if plan.mode == "unanswerable":
        reason = (
            plan.unanswerable_reason
            or "The storm reports dataset does not contain information to answer this question."
        )
        return AskResponse(
            question=q,
            answer=f"Not in the data. {reason}",
            mode="unanswerable",
            not_in_data=True,
            planner_used=planner_used,
            query_plan=plan.model_dump(mode="json"),
        ).model_dump(mode="json")

    db_stats = get_db_stats(conn)
    if plan.mode == "analytical":
        result = execute_analytical(conn, plan, db_stats)
    else:
        result = execute_retrieval(conn, plan, db_stats)

    return AskResponse(
        question=q,
        mode=plan.mode,
        planner_used=planner_used,
        query_plan=plan.model_dump(mode="json"),
        **result.model_dump(),
    ).model_dump(mode="json")
