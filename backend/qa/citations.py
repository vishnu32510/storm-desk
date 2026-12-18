"""Rule-based verbatim quote citation collector for Storm Desk answers."""

from __future__ import annotations

import re
import sqlite3
from typing import Any, Callable

from backend.planner import QueryFilters
from backend.qa.models import Citation
from backend.qa.sql import METRIC_COLUMN_MAP

# Ordered rules: (predicate(filters), field_name, value_column, quote_column)
_FILTER_CITATION_RULES: tuple[tuple[Callable[[QueryFilters], bool], str, str, str], ...] = (
    (lambda f: bool(f.has_deaths), "deaths", "deaths", "deaths_quote"),
    (lambda f: bool(f.has_injuries), "injuries", "injuries", "injuries_quote"),
    (
        lambda f: bool(f.has_damage_usd or f.min_damage_usd is not None),
        "property_damage_usd",
        "property_damage_usd",
        "property_damage_usd_quote",
    ),
    (
        lambda f: f.min_wind_mph is not None,
        "wind_speed_mph",
        "wind_speed_mph",
        "wind_speed_mph_quote",
    ),
    (
        lambda f: f.min_hail_in is not None or "Hail" in f.event_types,
        "hail_size_in",
        "hail_size_in",
        "hail_size_in_quote",
    ),
    (
        lambda f: bool(f.tornado_ratings or f.min_tornado_rating),
        "tornado_rating",
        "tornado_rating",
        "tornado_rating_quote",
    ),
)


def _term_variants(term: str) -> list[str]:
    t = term.lower().strip()
    if not t:
        return []
    variants = [t]
    if len(t) > 4 and t.endswith("ies"):
        variants.append(t[:-3] + "y")
    elif len(t) > 4 and t.endswith("es"):
        variants.append(t[:-2])
        variants.append(t[:-1])
    elif len(t) > 3 and t.endswith("s"):
        variants.append(t[:-1])
    return variants


def _sentence_spans(raw_text: str) -> list[tuple[int, int]]:
    """Split text into verbatim sentence spans without breaking on decimals or a.m./p.m."""
    spans: list[tuple[int, int]] = []
    start = 0
    n = len(raw_text)
    for m in re.finditer(r"(?:\n+|(?<!\d)[.!?](?=\s+[A-Z0-9\"'(]|$))", raw_text):
        end = m.end()
        # Avoid breaking inside common abbreviations like "a.m.", "p.m.", "St.", "Mr."
        prefix = raw_text[max(start, m.start() - 4) : end].lower()
        if re.search(r"(?:^|\s)(?:a\.|p\.|a\.m\.|p\.m\.|st\.|dr\.|mr\.|mrs\.|mt\.)$", prefix):
            continue
        if raw_text[start:end].strip():
            spans.append((start, end))
        start = end
    if start < n and raw_text[start:n].strip():
        spans.append((start, n))
    return spans


def extract_verbatim_snippet(raw_text: str, terms: list[str]) -> str:
    """Return an exact verbatim sentence/span from `raw_text` containing one of `terms`."""
    if not raw_text:
        return ""
    spans = _sentence_spans(raw_text)
    if not spans:
        return raw_text[:200]

    term_groups = [_term_variants(t) for t in terms if t.strip()]
    best_span: tuple[int, int] | None = None
    best_hits = 0

    for start, end in spans:
        chunk = raw_text[start:end].strip()
        if not chunk:
            continue
        chunk_lower = chunk.lower()
        hits = sum(1 for variants in term_groups if any(v in chunk_lower for v in variants))
        if hits > best_hits:
            best_hits = hits
            best_span = (start, end)

    if best_span is not None:
        snippet = raw_text[best_span[0] : best_span[1]].strip()
        if snippet in raw_text:
            return snippet

    first = raw_text[spans[0][0] : spans[0][1]].strip()
    return first if first in raw_text else raw_text[:180]


def _pick_row_citation(
    row: sqlite3.Row,
    metric: str | None,
    filters: QueryFilters,
) -> tuple[str, Any, str] | None:
    """Select the single most relevant `(field_name, value, verbatim_quote)` for one row."""
    if metric and metric != "reports":
        col, quote_col, _ = METRIC_COLUMN_MAP[metric]
        if quote_col and row[quote_col]:
            val = row["tornado_rating"] if metric == "tornado_rating" else row[col]
            return metric, val, row[quote_col]

    for predicate, field_name, val_col, quote_col in _FILTER_CITATION_RULES:
        if predicate(filters) and row[quote_col]:
            return field_name, row[val_col], row[quote_col]

    if filters.text_terms:
        snippet = extract_verbatim_snippet(row["raw_text"], filters.text_terms)
        if snippet:
            return "text", ", ".join(filters.text_terms), snippet

    if row["event_type_quote"]:
        return "event_type", row["event_type"], row["event_type_quote"]

    fallback = extract_verbatim_snippet(row["raw_text"], [])
    return ("text", None, fallback) if fallback else None


def collect_citations(
    rows: list[sqlite3.Row],
    metric: str | None,
    filters: QueryFilters,
    limit: int = 25,
) -> tuple[list[Citation], dict[str, list[str]]]:
    """Collect exact verbatim quote citations for matching rows."""
    citations: list[Citation] = []
    quotes_by_report: dict[str, list[str]] = {}

    for row in rows[:limit]:
        picked = _pick_row_citation(row, metric, filters)
        if picked is None:
            continue
        field_name, val, quote = picked
        rid = row["id"]
        citations.append(
            Citation(
                report_id=rid,
                field=field_name,
                value=val,
                quote=quote,
                state=row["state"],
                county=row["county"],
                date=row["date"],
            )
        )
        quotes_by_report.setdefault(rid, []).append(quote)

    return citations, quotes_by_report
