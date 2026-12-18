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
from .providers import (
    _default_gemini_model,
    _default_groq_model,
    _default_ollama_model,
    build_adk_model,
)
from .tools import run_readonly_sql, search_reports_fts, select_citations

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def resolve_agent_model(model: str | None = None, provider: str = "gemini") -> str:
    if model and model.strip():
        return model.strip()
    p = provider.strip().lower()
    if p == "groq":
        return _default_groq_model()
    if p == "ollama":
        return _default_ollama_model()
    return _default_gemini_model()


def create_storm_desk_agent(
    model: str | None = None,
    provider: str = "gemini",
) -> LlmAgent:
    """Build the Storm Desk Google ADK `LlmAgent` for Gemini, Groq, or local Ollama."""
    resolved_model = resolve_agent_model(model, provider=provider)
    adk_model = (
        resolved_model
        if provider.strip().lower() == "gemini"
        else build_adk_model(provider, resolved_model)
    )
    return LlmAgent(
        name="storm_desk_analyst",
        model=adk_model,
        description="Source-grounded NOAA storm underwriting SQL & FTS5 analyst.",
        instruction=ADK_SYSTEM_INSTRUCTION,
        tools=[run_readonly_sql, search_reports_fts, select_citations],
    )


# Standard Google ADK entry point discovered by `adk web`, `adk run`, and `adk api_server`
root_agent = create_storm_desk_agent()
