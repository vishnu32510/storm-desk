"""Canonical Google ADK `root_agent` definition for Storm Desk.

Launch Google's built-in ADK Developer Web UI from the repository root:
    uv run adk web adk_app --port 8001

Or run interactively in the terminal:
    uv run adk run adk_app/storm_desk_agent
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from google.adk.agents import LlmAgent

from .prompts import ADK_SYSTEM_INSTRUCTION
from .tools import run_readonly_sql, search_reports_fts, select_citations

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def resolve_agent_model(model: str | None = None) -> str:
    return (
        model
        or os.getenv("GEMINI_AGENT_MODEL", "").strip()
        or os.getenv("GEMINI_QA_MODEL", "").strip()
        or os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite").strip()
    )


def create_storm_desk_agent(model: str | None = None) -> LlmAgent:
    """Build the Storm Desk Google ADK `LlmAgent` with read-only SQLite + FTS5 tools."""
    return LlmAgent(
        name="storm_desk_analyst",
        model=resolve_agent_model(model),
        description="Source-grounded NOAA storm underwriting SQL & FTS5 analyst.",
        instruction=ADK_SYSTEM_INSTRUCTION,
        tools=[run_readonly_sql, search_reports_fts, select_citations],
    )


# Standard Google ADK entry point discovered by `adk web`, `adk run`, and `adk api_server`
root_agent = create_storm_desk_agent()
