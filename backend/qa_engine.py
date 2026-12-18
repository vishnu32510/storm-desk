"""Backwards-compatible entry point re-exporting the modular `backend.qa` package."""

from __future__ import annotations

import sqlite3
from typing import Any

from backend.db import get_db_stats
from backend.planner import QueryPlan
from backend.qa.engine import answer_question
from backend.qa.operations import execute_retrieval
from backend.qa.sql import METRIC_COLUMN_MAP


def _execute_retrieval(conn: sqlite3.Connection, plan: QueryPlan) -> dict[str, Any]:
    """Compatibility helper returning a plain dict matching the legacy test signature."""
    return execute_retrieval(conn, plan, get_db_stats(conn)).model_dump(mode="json")


__all__ = ["METRIC_COLUMN_MAP", "_execute_retrieval", "answer_question"]
