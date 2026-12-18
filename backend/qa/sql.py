"""Parameterized SQLite + FTS5 query builder and deterministic SQL aggregates."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from typing import Any

from backend.db import EF_TO_NUM
from backend.planner import QueryFilters
from backend.qa.models import MapStats

METRIC_COLUMN_MAP: dict[str, tuple[str, str | None, str]] = {
    # metric -> (sql_column, quote_column, human_label)
    "reports": ("id", "event_type_quote", "storm reports"),
    "deaths": ("deaths", "deaths_quote", "reported deaths"),
    "injuries": ("injuries", "injuries_quote", "reported injuries"),
    "property_damage_usd": (
        "property_damage_usd",
        "property_damage_usd_quote",
        "reported property damage",
    ),
    "hail_size_in": ("hail_size_in", "hail_size_in_quote", "hail size"),
    "wind_speed_mph": ("wind_speed_mph", "wind_speed_mph_quote", "wind speed"),
    "tornado_rating": (
        "tornado_rating_num",
        "tornado_rating_quote",
        "tornado EF rating",
    ),
}

ALLOWED_GROUP_COLUMNS: frozenset[str] = frozenset(
    {"state", "event_type", "tornado_rating"}
)


def format_usd(amount: float | int) -> str:
    val = float(amount)
    if val.is_integer():
        return f"${int(val):,}"
    return f"${val:,.2f}"


def format_metric_value(metric: str, value: Any) -> str:
    if value is None:
        return "N/A"
    if metric == "property_damage_usd":
        return format_usd(value)
    if metric == "wind_speed_mph":
        v = float(value)
        return f"{int(v) if v.is_integer() else round(v, 2)} mph"
    if metric == "hail_size_in":
        v = float(value)
        return f"{int(v) if v.is_integer() else round(v, 2)} in"
    if metric == "tornado_rating":
        return f"EF{value}" if isinstance(value, int) else str(value)
    if metric in ("deaths", "injuries", "reports"):
        return f"{int(value):,}"
    return str(value)


def normalize_number(value: float | int | None) -> int | float | None:
    if value is None:
        return None
    v = float(value)
    return int(v) if v.is_integer() else round(v, 2)


def build_fts_query(terms: list[str], mode: str = "all") -> str:
    clean_terms: list[str] = []
    for t in terms:
        tok = re.sub(r"[^a-zA-Z0-9\s-]", "", t).strip()
        if tok:
            clean_terms.append(f'"{tok}"' if " " in tok else f'"{tok}"*')
    if not clean_terms:
        return ""
    joiner = " OR " if mode == "any" else " AND "
    return joiner.join(clean_terms)


def describe_scope(filters: QueryFilters, metric: str | None = None) -> str:
    parts: list[str] = []
    if filters.event_types:
        parts.append(f"classified as {'/'.join(filters.event_types)}")
    if filters.event_type_is_null is True:
        parts.append("with unspecified event type")
    if filters.tornado_ratings:
        parts.append(f"rated {'/'.join(filters.tornado_ratings)}")
    if filters.min_tornado_rating:
        parts.append(f"rated {filters.min_tornado_rating}+")
    if filters.damaged_categories:
        parts.append("damaging " + ", ".join(filters.damaged_categories))
    if filters.has_deaths and metric != "deaths":
        parts.append("with reported deaths")
    if filters.has_injuries and metric != "injuries":
        parts.append("with reported injuries")
    if filters.has_damage_usd and metric != "property_damage_usd":
        parts.append("with reported dollar property damage")
    if filters.min_wind_mph is not None:
        parts.append(f"with wind >= {filters.min_wind_mph} mph")
    if filters.min_hail_in is not None:
        parts.append(f"with hail >= {filters.min_hail_in} in")
    if filters.min_damage_usd is not None:
        parts.append(f"with damage >= {format_usd(filters.min_damage_usd)}")
    if filters.county:
        parts.append(f"in {filters.county} County")
    if filters.state:
        parts.append(f"in {filters.state}")
    if filters.month:
        parts.append(f"in month {filters.month:02d}")
    if filters.text_terms:
        parts.append(f"matching {', '.join(repr(t) for t in filters.text_terms)}")
    return " ".join(parts) if parts else "across all reports"


@dataclass(frozen=True)
class AggregateSummary:
    count: int
    total: int | float | None
    avg: float | None
    min_val: int | float | None
    max_val: int | float | None
    mapped_count: int

    @property
    def map_stats(self) -> MapStats:
        return MapStats(
            total_matching=self.count,
            mapped_count=self.mapped_count,
            unmapped_count=self.count - self.mapped_count,
        )


class ReportQuery:
    """Builds parameterized SQLite WHERE/JOIN clauses once for rows, aggregates, and breakdowns."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        filters: QueryFilters,
        *,
        use_fts: bool = False,
        extra_clauses: list[str] | None = None,
        extra_params: list[Any] | None = None,
    ) -> None:
        self.conn = conn
        self.filters = filters
        self.use_fts = use_fts and bool(filters.text_terms)
        self.joins: list[str] = []
        self.clauses: list[str] = []
        self.params: list[Any] = []
        self._build_base()
        if extra_clauses:
            self.clauses.extend(extra_clauses)
        if extra_params:
            self.params.extend(extra_params)

    def _build_base(self) -> None:
        f = self.filters
        if self.use_fts:
            fts_q = build_fts_query(f.text_terms, f.text_match_mode)
            if fts_q:
                self.joins.append("JOIN reports_fts fts ON fts.id = r.id")
                self.clauses.append("reports_fts MATCH ?")
                self.params.append(fts_q)
            else:
                self.use_fts = False

        if f.state:
            self.clauses.append("LOWER(r.state) = LOWER(?)")
            self.params.append(f.state)
        if f.county:
            self.clauses.append("LOWER(r.county) LIKE LOWER(?)")
            self.params.append(f"%{f.county}%")
        if f.event_types:
            ph = ", ".join("?" for _ in f.event_types)
            if "Hail" in f.event_types:
                self.clauses.append(f"(r.event_type IN ({ph}) OR r.hail_size_in IS NOT NULL)")
            else:
                self.clauses.append(f"r.event_type IN ({ph})")
            self.params.extend(f.event_types)
        if f.event_type_is_null is True:
            self.clauses.append("r.event_type IS NULL")
        if f.damaged_categories:
            ph = ", ".join("?" for _ in f.damaged_categories)
            self.clauses.append(
                f"EXISTS (SELECT 1 FROM report_damaged rd WHERE rd.report_id = r.id AND rd.category IN ({ph}))"
            )
            self.params.extend(f.damaged_categories)
        if f.tornado_ratings:
            ph = ", ".join("?" for _ in f.tornado_ratings)
            self.clauses.append(f"r.tornado_rating IN ({ph})")
            self.params.extend(f.tornado_ratings)
        if f.min_tornado_rating and f.min_tornado_rating in EF_TO_NUM:
            self.clauses.append("r.tornado_rating_num >= ?")
            self.params.append(EF_TO_NUM[f.min_tornado_rating])
        if f.date_from:
            self.clauses.append("r.date >= ?")
            self.params.append(f.date_from)
        if f.date_to:
            self.clauses.append("r.date <= ?")
            self.params.append(f.date_to)
        if f.month and 1 <= f.month <= 12:
            self.clauses.append("SUBSTR(r.date, 6, 2) = ?")
            self.params.append(f"{f.month:02d}")
        if f.min_wind_mph is not None:
            self.clauses.append("r.wind_speed_mph >= ?")
            self.params.append(f.min_wind_mph)
        if f.min_hail_in is not None:
            self.clauses.append("r.hail_size_in >= ?")
            self.params.append(f.min_hail_in)
        if f.min_damage_usd is not None:
            self.clauses.append("r.property_damage_usd >= ?")
            self.params.append(f.min_damage_usd)
        if f.has_deaths is True:
            self.clauses.append("r.deaths > 0")
        if f.has_injuries is True:
            self.clauses.append("r.injuries > 0")
        if f.has_damage_usd is True:
            self.clauses.append("r.property_damage_usd IS NOT NULL AND r.property_damage_usd > 0")

    def with_clause(self, clause: str, *params: Any) -> ReportQuery:
        """Return a new ReportQuery with an additional parameterized WHERE condition."""
        clone = ReportQuery(
            self.conn,
            self.filters,
            use_fts=self.use_fts,
            extra_clauses=[clause],
            extra_params=list(params),
        )
        # Preserve any previously appended extra clauses beyond base
        clone.clauses = [*self.clauses, clause]
        clone.params = [*self.params, *params]
        return clone

    @property
    def join_sql(self) -> str:
        return " ".join(self.joins)

    def _where_sql(self, extra_clauses: list[str] | None = None) -> str:
        all_clauses = [*self.clauses, *(extra_clauses or [])]
        return f"WHERE {' AND '.join(all_clauses)}" if all_clauses else ""

    def fetch_rows(self, order_sql: str, limit: int = 100) -> list[sqlite3.Row]:
        sql = f"SELECT r.* FROM reports r {self.join_sql} {self._where_sql()} {order_sql} LIMIT ?"
        return self.conn.execute(sql, [*self.params, limit]).fetchall()

    def aggregate(self, metric_col: str | None = None) -> AggregateSummary:
        """Run deterministic COUNT/SUM/AVG/MIN/MAX and map coverage directly in SQLite."""
        if metric_col and metric_col != "id":
            select_sql = f"""
                COUNT(*) AS cnt,
                SUM(r.{metric_col}) AS total_val,
                AVG(r.{metric_col}) AS avg_val,
                MIN(r.{metric_col}) AS min_val,
                MAX(r.{metric_col}) AS max_val,
                SUM(CASE WHEN r.lat IS NOT NULL AND r.lon IS NOT NULL THEN 1 ELSE 0 END) AS mapped_cnt
            """
        else:
            select_sql = """
                COUNT(*) AS cnt,
                NULL AS total_val,
                NULL AS avg_val,
                NULL AS min_val,
                NULL AS max_val,
                SUM(CASE WHEN r.lat IS NOT NULL AND r.lon IS NOT NULL THEN 1 ELSE 0 END) AS mapped_cnt
            """
        row = self.conn.execute(
            f"SELECT {select_sql} FROM reports r {self.join_sql} {self._where_sql()}",
            self.params,
        ).fetchone()
        return AggregateSummary(
            count=int(row["cnt"] or 0),
            total=normalize_number(row["total_val"]),
            avg=round(float(row["avg_val"]), 2) if row["avg_val"] is not None else None,
            min_val=normalize_number(row["min_val"]),
            max_val=normalize_number(row["max_val"]),
            mapped_count=int(row["mapped_cnt"] or 0),
        )

    def group_by_column(
        self,
        grp_col: str,
        metric: str,
        metric_col: str,
        top_n: int,
    ) -> list[sqlite3.Row]:
        """Single unified SQL GROUP BY query (no duplicated WHERE/no-WHERE branches)."""
        if grp_col not in ALLOWED_GROUP_COLUMNS:
            raise ValueError(f"Unsupported group_by column: {grp_col!r}")
        if metric == "reports":
            agg_expr = "COUNT(*)"
        elif metric in ("wind_speed_mph", "hail_size_in", "tornado_rating"):
            agg_expr = f"MAX(r.{metric_col})"
        else:
            agg_expr = f"SUM(r.{metric_col})"

        where_sql = self._where_sql([f"r.{grp_col} IS NOT NULL"])
        sql = f"""
            SELECT r.{grp_col} AS grp, {agg_expr} AS agg_val, COUNT(*) AS cnt
            FROM reports r
            {self.join_sql}
            {where_sql}
            GROUP BY r.{grp_col}
            ORDER BY agg_val DESC, grp ASC
            LIMIT ?
        """
        return self.conn.execute(sql, [*self.params, top_n]).fetchall()

    def group_by_damaged(self, top_n: int) -> list[sqlite3.Row]:
        sql = f"""
            SELECT rd.category AS grp, COUNT(DISTINCT r.id) AS cnt
            FROM reports r
            JOIN report_damaged rd ON rd.report_id = r.id
            {self.join_sql}
            {self._where_sql()}
            GROUP BY rd.category
            ORDER BY cnt DESC, grp ASC
            LIMIT ?
        """
        return self.conn.execute(sql, [*self.params, top_n]).fetchall()

    def fetch_damaged_rows(self, limit: int = 100) -> list[sqlite3.Row]:
        sql = f"""
            SELECT DISTINCT r.*
            FROM reports r
            JOIN report_damaged rd ON rd.report_id = r.id
            {self.join_sql}
            {self._where_sql()}
            ORDER BY r.date DESC, r.id ASC
            LIMIT ?
        """
        return self.conn.execute(sql, [*self.params, limit]).fetchall()
