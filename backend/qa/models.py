"""Typed Pydantic response models for the Storm Desk Q&A API contract."""

from __future__ import annotations

import sqlite3
from typing import Any, Literal

from pydantic import BaseModel, Field


class MapStats(BaseModel):
    total_matching: int = 0
    mapped_count: int = 0
    unmapped_count: int = 0


class Citation(BaseModel):
    report_id: str
    field: str
    value: Any = None
    quote: str
    state: str
    county: str
    date: str


class ExecutionResult(BaseModel):
    answer: str
    not_in_data: bool = False
    sources: list[Citation] = Field(default_factory=list)
    reports: list[dict[str, Any]] = Field(default_factory=list)
    map_stats: MapStats = Field(default_factory=MapStats)
    stats: dict[str, Any] = Field(default_factory=dict)


class AskResponse(ExecutionResult):
    question: str
    mode: Literal["analytical", "retrieval", "unanswerable"]
    planner_used: str
    session_id: str | None = None
    query_plan: dict[str, Any] | None = None


def empty_result(
    answer: str,
    *,
    not_in_data: bool = True,
    stats: dict[str, Any] | None = None,
) -> ExecutionResult:
    """Build a consistent empty ExecutionResult (refusal, 0 matches, or missing extraction)."""
    return ExecutionResult(
        answer=answer,
        not_in_data=not_in_data,
        stats=stats or {},
    )


def map_stats_from_rows(rows: list[sqlite3.Row]) -> MapStats:
    total = len(rows)
    mapped = sum(1 for r in rows if r["lat"] is not None and r["lon"] is not None)
    return MapStats(
        total_matching=total,
        mapped_count=mapped,
        unmapped_count=total - mapped,
    )
