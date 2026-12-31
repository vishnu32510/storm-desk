"""Lightweight Slack Incoming Webhook notifications for Storm Desk.

Sends formatted alerts after:
1. Extraction pipeline runs (`notify_extraction_complete`)
2. Single Query API (`POST /api/ask` with `engine="planner"`) (`notify_single_query_result`)

Webhook URL is read strictly from `SLACK_WEBHOOK_URL` (GCP Secret Manager / local `.env`)
and is never logged or committed.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any

import httpx

logger = logging.getLogger("storm_desk")

_SLACK_URL_RE = re.compile(r"https://hooks\.slack\.com/services/[^\s'\"]+")


def _redact_webhook(text: str) -> str:
    return _SLACK_URL_RE.sub("https://hooks.slack.com/services/REDACTED", text)


def _truncate(text: str, limit: int = 1200) -> str:
    cleaned = (text or "").strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def send_slack_message(
    text: str,
    *,
    webhook_url: str | None = None,
    username: str = "Storm Desk",
    icon_emoji: str = ":zap:",
    timeout: float = 5.0,
) -> bool:
    """POST a message to Slack Incoming Webhook. Never raises and never logs secrets."""
    if os.getenv("PYTEST_CURRENT_TEST") and webhook_url is None:
        return False

    url = (webhook_url if webhook_url is not None else os.getenv("SLACK_WEBHOOK_URL", "")).strip()
    if not url:
        return False

    payload: dict[str, Any] = {
        "username": username,
        "icon_emoji": icon_emoji,
        "text": text,
    }
    try:
        resp = httpx.post(url, json=payload, timeout=timeout)
        resp.raise_for_status()
        return True
    except Exception as exc:
        logger.warning("[SLACK] Notification failed: %s", _redact_webhook(str(exc))[:200])
        return False


def notify_extraction_complete(
    *,
    source: str,
    total_valid: int,
    failed_ids: list[str],
    synced: bool,
    provider: str,
    model: str | None = None,
    public_url: str | None = None,
    webhook_url: str | None = None,
) -> bool:
    """Send a concise extraction completion alert to Slack."""
    status_emoji = ":white_check_mark:" if not failed_ids else ":warning:"
    status_label = "Completed" if not failed_ids else f"Completed with {len(failed_ids)} failure(s)"
    sync_label = "Live SQLite synced" if synced else "Local file only (no sync webhook)"
    model_str = f"{provider} / {model}" if model else provider

    lines = [
        f"{status_emoji} *Storm Desk Extraction {status_label}*",
        f"• *Source:* `{source}`",
        f"• *Model:* `{model_str}`",
        f"• *Total Valid Records:* *{total_valid}* | *Failed:* {len(failed_ids)}",
        f"• *SQLite Refresh:* {sync_label}",
    ]
    if failed_ids:
        lines.append(f"• *Failed IDs:* `{', '.join(failed_ids[:10])}`")

    base_url = (public_url if public_url is not None else os.getenv("STORM_PUBLIC_URL", "")).strip().rstrip("/")
    if base_url:
        lines.append(f"<{base_url}|Open Storm Desk>  |  <{base_url}/metrics|View Pipeline Metrics>")

    return send_slack_message("\n".join(lines), webhook_url=webhook_url)


def notify_single_query_result(
    question: str,
    result: dict[str, Any],
    *,
    public_url: str | None = None,
    webhook_url: str | None = None,
) -> bool:
    """Send a Single Query (`engine="planner"`) Q&A response and top citations to Slack."""
    answer = _truncate(str(result.get("answer") or ""), 1200)
    planner_used = str(result.get("planner_used") or "direct")
    reports = result.get("reports") or []
    sources = result.get("sources") or []

    lines = [
        ":mag: *Storm Desk Single Query*",
        f"*Q:* {_truncate(question, 300)}",
        f"*A:* {answer}",
        f"• *Engine:* `{planner_used}` | *Matching Reports:* {len(reports)} | *Citations:* {len(sources)}",
    ]

    if sources:
        cite_lines: list[str] = []
        for src in sources[:3]:
            rid = src.get("report_id") or src.get("id") or ""
            quote = _truncate(str(src.get("quote") or ""), 120)
            if rid and quote:
                cite_lines.append(f"  - `{rid}`: “{quote}”")
            elif rid:
                cite_lines.append(f"  - `{rid}`")
        if cite_lines:
            lines.append("*Top Sources:*\n" + "\n".join(cite_lines))

    base_url = (public_url if public_url is not None else os.getenv("STORM_PUBLIC_URL", "")).strip().rstrip("/")
    if base_url:
        lines.append(f"<{base_url}|Open Storm Desk>")

    return send_slack_message("\n".join(lines), webhook_url=webhook_url)


def notify_billing_alert(
    *,
    project_id: str,
    cost_amount: float,
    budget_amount: float,
    currency: str,
    action: str,
    budget_name: str = "Storm Desk Monthly Budget",
    webhook_url: str | None = None,
) -> bool:
    """Send a GCP billing budget / kill-switch notification to Slack."""
    icon = ":rotating_light:" if action == "billing_disabled" else ":warning:"
    lines = [
        f"{icon} *Storm Desk GCP Billing Alert — {budget_name}*",
        f"• *Project:* `{project_id}`",
        f"• *Actual Spend:* `{cost_amount:.2f} {currency}` / *Budget:* `{budget_amount:.2f} {currency}`",
        f"• *Action Taken:* `{action}`",
    ]
    return send_slack_message("\n".join(lines), webhook_url=webhook_url)
