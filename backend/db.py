"""SQLite + FTS5 ingestion and storage layer for Storm Desk.

Joins raw metadata & full report text from `storm_reports.csv` with validated structured
extractions from `records.jsonl` into a local SQLite database with FTS5 full-text search.
Blank coordinates are strictly stored as SQL NULL so pins are never plotted at (0, 0).
"""

from __future__ import annotations

import csv
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

from extraction.schema import StormRecord
from extraction.validator import resolve_csv_files, resolve_jsonl_files

EF_TO_NUM: dict[str, int] = {
    "EF0": 0,
    "EF1": 1,
    "EF2": 2,
    "EF3": 3,
    "EF4": 4,
    "EF5": 5,
}

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reports (
    id TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    county TEXT NOT NULL,
    date TEXT NOT NULL,
    time TEXT NOT NULL,
    lat REAL,
    lon REAL,
    raw_text TEXT NOT NULL,
    has_extracted INTEGER NOT NULL DEFAULT 0,
    event_type TEXT,
    event_type_quote TEXT,
    deaths INTEGER,
    deaths_quote TEXT,
    injuries INTEGER,
    injuries_quote TEXT,
    property_damage_usd REAL,
    property_damage_usd_quote TEXT,
    hail_size_in REAL,
    hail_size_in_quote TEXT,
    wind_speed_mph REAL,
    wind_speed_mph_quote TEXT,
    tornado_rating TEXT,
    tornado_rating_quote TEXT,
    tornado_rating_num INTEGER,
    damaged_json TEXT NOT NULL DEFAULT '[]',
    summary TEXT,
    row_sha256 TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS report_damaged (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id TEXT NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    category TEXT NOT NULL,
    quote TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_reports_state ON reports(state);
CREATE INDEX IF NOT EXISTS idx_reports_state_lower ON reports(LOWER(state));
CREATE INDEX IF NOT EXISTS idx_reports_event_type ON reports(event_type);
CREATE INDEX IF NOT EXISTS idx_reports_date ON reports(date);
CREATE INDEX IF NOT EXISTS idx_reports_damage ON reports(property_damage_usd);
CREATE INDEX IF NOT EXISTS idx_reports_wind ON reports(wind_speed_mph);
CREATE INDEX IF NOT EXISTS idx_reports_hail ON reports(hail_size_in);
CREATE INDEX IF NOT EXISTS idx_reports_ef_num ON reports(tornado_rating_num);
CREATE INDEX IF NOT EXISTS idx_damaged_cat ON report_damaged(category);
CREATE INDEX IF NOT EXISTS idx_damaged_report ON report_damaged(report_id);

CREATE VIRTUAL TABLE IF NOT EXISTS reports_fts USING fts5(
    id UNINDEXED,
    state,
    county,
    raw_text,
    summary,
    tokenize = 'porter unicode61'
);

CREATE TABLE IF NOT EXISTS extraction_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_sha256 TEXT,
    processed_reports INTEGER NOT NULL,
    total_valid_in_jsonl INTEGER NOT NULL,
    failed_count INTEGER NOT NULL DEFAULT 0,
    failed_ids_json TEXT NOT NULL DEFAULT '[]',
    failed_errors_json TEXT NOT NULL DEFAULT '{}',
    total_retries INTEGER NOT NULL DEFAULT 0,
    total_duration_s REAL NOT NULL,
    avg_batch_duration_s REAL NOT NULL,
    avg_seconds_per_report REAL NOT NULL,
    rows_per_sec REAL NOT NULL DEFAULT 0,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    thoughts_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    completed_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS extraction_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    batch_index INTEGER NOT NULL,
    total_batches INTEGER NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_sha256 TEXT,
    response_id TEXT,
    report_ids_json TEXT NOT NULL DEFAULT '[]',
    batch_size INTEGER NOT NULL,
    llm_duration_s REAL NOT NULL,
    total_batch_duration_s REAL NOT NULL,
    rows_per_sec REAL NOT NULL DEFAULT 0,
    retry_count INTEGER NOT NULL DEFAULT 0,
    retry_details_json TEXT NOT NULL DEFAULT '[]',
    valid_count INTEGER NOT NULL,
    failed_ids_json TEXT NOT NULL DEFAULT '[]',
    warning_count INTEGER NOT NULL DEFAULT 0,
    batch_error TEXT,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    thoughts_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    completed_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_batches_run_id ON extraction_batches(run_id);
"""


def _parse_coord(raw: str | None) -> float | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _file_sig(path: Path | None) -> str:
    if path is None or not path.exists():
        return "missing"
    st = path.stat()
    return f"{st.st_size}:{int(st.st_mtime_ns)}"


def _files_sig(paths: list[Path]) -> str:
    if not paths:
        return "missing"
    return ",".join(f"{p.name}={_file_sig(p)}" for p in paths)


def _source_fingerprint(
    csv_files: list[Path],
    jsonl_files: list[Path],
    metrics_files: list[Path],
) -> str:
    return (
        f"csv=[{_files_sig(csv_files)}]|"
        f"jsonl=[{_files_sig(jsonl_files)}]|"
        f"metrics=[{_files_sig(metrics_files)}]"
    )


def _load_records_jsonl(jsonl_path: Path) -> dict[str, StormRecord]:
    """Load validated records from one `.jsonl` file or all `*.jsonl` shards in a directory."""
    records: dict[str, StormRecord] = {}
    for shard in resolve_jsonl_files(jsonl_path):
        with shard.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = StormRecord.model_validate_json(line)
                    records[rec.id] = rec
                except Exception:
                    continue
    return records


def get_connection(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def _compute_row_sha256(csv_row: dict[str, str], rec: StormRecord | None) -> str:
    payload = {
        "csv": {
            "id": csv_row.get("id", ""),
            "state": csv_row.get("state", ""),
            "county": csv_row.get("county", ""),
            "date": csv_row.get("date", ""),
            "time": csv_row.get("time", ""),
            "lat": csv_row.get("lat", ""),
            "lon": csv_row.get("lon", ""),
            "text": csv_row.get("text", ""),
        },
        "rec": rec.model_dump(mode="json") if rec is not None else None,
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _has_incremental_schema(conn: sqlite3.Connection) -> bool:
    try:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(reports)").fetchall()}
        return "row_sha256" in cols
    except sqlite3.OperationalError:
        return False


def _upsert_report_row(
    conn: sqlite3.Connection,
    row: dict[str, str],
    rec: StormRecord | None,
    row_hash: str,
) -> None:
    rid = row["id"]
    lat = _parse_coord(row.get("lat"))
    lon = _parse_coord(row.get("lon"))

    if rec is not None:
        ef_val = rec.tornado_rating.value
        ef_num = EF_TO_NUM.get(ef_val) if ef_val else None
        damaged_list = [{"value": item.value, "quote": item.quote} for item in rec.damaged]
        conn.execute(
            """
            INSERT INTO reports (
                id, state, county, date, time, lat, lon, raw_text,
                has_extracted,
                event_type, event_type_quote,
                deaths, deaths_quote,
                injuries, injuries_quote,
                property_damage_usd, property_damage_usd_quote,
                hail_size_in, hail_size_in_quote,
                wind_speed_mph, wind_speed_mph_quote,
                tornado_rating, tornado_rating_quote, tornado_rating_num,
                damaged_json, summary, row_sha256
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?,
                1,
                ?, ?,
                ?, ?,
                ?, ?,
                ?, ?,
                ?, ?,
                ?, ?,
                ?, ?, ?,
                ?, ?, ?
            )
            ON CONFLICT(id) DO UPDATE SET
                state = excluded.state,
                county = excluded.county,
                date = excluded.date,
                time = excluded.time,
                lat = excluded.lat,
                lon = excluded.lon,
                raw_text = excluded.raw_text,
                has_extracted = excluded.has_extracted,
                event_type = excluded.event_type,
                event_type_quote = excluded.event_type_quote,
                deaths = excluded.deaths,
                deaths_quote = excluded.deaths_quote,
                injuries = excluded.injuries,
                injuries_quote = excluded.injuries_quote,
                property_damage_usd = excluded.property_damage_usd,
                property_damage_usd_quote = excluded.property_damage_usd_quote,
                hail_size_in = excluded.hail_size_in,
                hail_size_in_quote = excluded.hail_size_in_quote,
                wind_speed_mph = excluded.wind_speed_mph,
                wind_speed_mph_quote = excluded.wind_speed_mph_quote,
                tornado_rating = excluded.tornado_rating,
                tornado_rating_quote = excluded.tornado_rating_quote,
                tornado_rating_num = excluded.tornado_rating_num,
                damaged_json = excluded.damaged_json,
                summary = excluded.summary,
                row_sha256 = excluded.row_sha256
            """,
            (
                rid,
                row["state"],
                row["county"],
                row["date"],
                row["time"],
                lat,
                lon,
                row["text"],
                rec.event_type.value,
                rec.event_type.quote,
                rec.deaths.value,
                rec.deaths.quote,
                rec.injuries.value,
                rec.injuries.quote,
                rec.property_damage_usd.value,
                rec.property_damage_usd.quote,
                rec.hail_size_in.value,
                rec.hail_size_in.quote,
                rec.wind_speed_mph.value,
                rec.wind_speed_mph.quote,
                ef_val,
                rec.tornado_rating.quote,
                ef_num,
                json.dumps(damaged_list, ensure_ascii=False),
                rec.summary,
                row_hash,
            ),
        )
        conn.execute("DELETE FROM report_damaged WHERE report_id = ?", (rid,))
        for item in rec.damaged:
            conn.execute(
                "INSERT INTO report_damaged (report_id, category, quote) VALUES (?, ?, ?)",
                (rid, item.value, item.quote),
            )
        summary_for_fts = rec.summary
    else:
        conn.execute(
            """
            INSERT INTO reports (
                id, state, county, date, time, lat, lon, raw_text, has_extracted, row_sha256
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            ON CONFLICT(id) DO UPDATE SET
                state = excluded.state,
                county = excluded.county,
                date = excluded.date,
                time = excluded.time,
                lat = excluded.lat,
                lon = excluded.lon,
                raw_text = excluded.raw_text,
                has_extracted = 0,
                event_type = NULL,
                event_type_quote = NULL,
                deaths = NULL,
                deaths_quote = NULL,
                injuries = NULL,
                injuries_quote = NULL,
                property_damage_usd = NULL,
                property_damage_usd_quote = NULL,
                hail_size_in = NULL,
                hail_size_in_quote = NULL,
                wind_speed_mph = NULL,
                wind_speed_mph_quote = NULL,
                tornado_rating = NULL,
                tornado_rating_quote = NULL,
                tornado_rating_num = NULL,
                damaged_json = '[]',
                summary = NULL,
                row_sha256 = excluded.row_sha256
            """,
            (
                rid,
                row["state"],
                row["county"],
                row["date"],
                row["time"],
                lat,
                lon,
                row["text"],
                row_hash,
            ),
        )
        conn.execute("DELETE FROM report_damaged WHERE report_id = ?", (rid,))
        summary_for_fts = ""

    conn.execute("DELETE FROM reports_fts WHERE id = ?", (rid,))
    conn.execute(
        "INSERT INTO reports_fts (id, state, county, raw_text, summary) VALUES (?, ?, ?, ?, ?)",
        (rid, row["state"], row["county"], row["text"], summary_for_fts),
    )


def init_db(
    csv_path: Path,
    jsonl_path: Path,
    db_path: Path,
    force_rebuild: bool = False,
    metrics_path: Path | None = None,
) -> dict[str, Any]:
    """Build or incrementally sync SQLite + FTS5 from CSV file(s), records JSONL, and metrics JSONL."""
    csv_files = resolve_csv_files(csv_path)
    jsonl_files = resolve_jsonl_files(jsonl_path)

    resolved_metrics = (
        metrics_path if metrics_path is not None else jsonl_path.parent / "extraction_runs.jsonl"
    )
    metrics_files = resolve_jsonl_files(resolved_metrics)
    fingerprint = _source_fingerprint(csv_files, jsonl_files, metrics_files)
    metrics_sig = _files_sig(metrics_files)
    conn = get_connection(db_path)
    try:
        if not force_rebuild and _has_incremental_schema(conn):
            conn.execute("CREATE INDEX IF NOT EXISTS idx_reports_state_lower ON reports(LOWER(state))")
            try:
                row = conn.execute(
                    "SELECT value FROM meta WHERE key = 'source_fingerprint'"
                ).fetchone()
                if row and row["value"] == fingerprint:
                    return get_db_stats(conn)
            except sqlite3.OperationalError:
                pass

        needs_full_init = force_rebuild or not _has_incremental_schema(conn)
        if needs_full_init:
            conn.executescript(
                """
                DROP TABLE IF EXISTS report_damaged;
                DROP TABLE IF EXISTS reports_fts;
                DROP TABLE IF EXISTS reports;
                DROP TABLE IF EXISTS extraction_batches;
                DROP TABLE IF EXISTS extraction_runs;
                DROP TABLE IF EXISTS meta;
                """
            )
            conn.executescript(SCHEMA_SQL)

        extracted_by_id = _load_records_jsonl(jsonl_path)

        existing_hashes: dict[str, str] = (
            {}
            if needs_full_init
            else {
                r["id"]: r["row_sha256"]
                for r in conn.execute("SELECT id, row_sha256 FROM reports").fetchall()
            }
        )
        prev_metrics_sig_row = (
            None
            if needs_full_init
            else conn.execute("SELECT value FROM meta WHERE key = 'metrics_sig'").fetchone()
        )
        prev_metrics_sig = prev_metrics_sig_row["value"] if prev_metrics_sig_row else None

        csv_ids: set[str] = set()
        with conn:
            # Stream rows across all resolved *.csv files inside one transaction: O(1) CSV RAM, 1 commit
            for file_path in csv_files:
                with file_path.open("r", encoding="utf-8", newline="") as f:
                    for row in csv.DictReader(f):
                        rid = row["id"]
                        csv_ids.add(rid)
                        rec = extracted_by_id.get(rid)
                        row_hash = _compute_row_sha256(row, rec)
                        # O(Delta) sync: skip unchanged rows completely
                        if existing_hashes.get(rid) == row_hash:
                            continue
                        _upsert_report_row(conn, row, rec, row_hash)

            # Remove rows deleted from the source CSV
            stale_ids = set(existing_hashes.keys()) - csv_ids
            for stale_id in stale_ids:
                conn.execute("DELETE FROM reports WHERE id = ?", (stale_id,))
                conn.execute("DELETE FROM reports_fts WHERE id = ?", (stale_id,))

            # Refresh metrics tables only when extraction_runs.jsonl changed
            if needs_full_init or prev_metrics_sig != metrics_sig:
                conn.execute("DELETE FROM extraction_batches")
                conn.execute("DELETE FROM extraction_runs")
                _ingest_metrics_jsonl(conn, resolved_metrics)

            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('source_fingerprint', ?)",
                (fingerprint,),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('metrics_sig', ?)",
                (metrics_sig,),
            )

        return get_db_stats(conn)
    finally:
        conn.close()


def _ingest_metrics_jsonl(conn: sqlite3.Connection, metrics_path: Path) -> None:
    """Load extraction telemetry from one `.jsonl` file or all `*.jsonl` shards in a directory."""
    files = resolve_jsonl_files(metrics_path)
    if not files:
        return
    for shard in files:
        with shard.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                kind = entry.get("type")
                if kind == "run_summary":
                    usage = entry.get("total_tokens") or {}
                    failed_ids = entry.get("failed_ids") or []
                    conn.execute(
                        """
                        INSERT INTO extraction_runs (
                            run_id, provider, model, prompt_sha256,
                            processed_reports, total_valid_in_jsonl,
                            failed_count, failed_ids_json, failed_errors_json,
                            total_retries, total_duration_s, avg_batch_duration_s,
                            avg_seconds_per_report, rows_per_sec,
                            prompt_tokens, completion_tokens, thoughts_tokens, total_tokens,
                            completed_at_utc
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(entry.get("run_id") or ""),
                            str(entry.get("provider") or ""),
                            str(entry.get("model") or ""),
                            entry.get("prompt_sha256"),
                            int(entry.get("processed_reports") or 0),
                            int(entry.get("total_valid_in_jsonl") or 0),
                            len(failed_ids),
                            json.dumps(failed_ids),
                            json.dumps(entry.get("failed_errors") or {}),
                            int(entry.get("total_retries") or 0),
                            float(entry.get("total_duration_s") or 0.0),
                            float(entry.get("avg_batch_duration_s") or 0.0),
                            float(entry.get("avg_seconds_per_report") or 0.0),
                            float(entry.get("rows_per_sec") or 0.0),
                            int(usage.get("prompt_tokens") or 0),
                            int(usage.get("completion_tokens") or 0),
                            int(usage.get("thoughts_tokens") or 0),
                            int(usage.get("total_tokens") or 0),
                            str(entry.get("completed_at_utc") or ""),
                        ),
                    )
                elif kind == "batch":
                    usage = entry.get("usage") or {}
                    conn.execute(
                        """
                        INSERT INTO extraction_batches (
                            run_id, batch_index, total_batches, provider, model,
                            prompt_sha256, response_id, report_ids_json, batch_size,
                            llm_duration_s, total_batch_duration_s, rows_per_sec,
                            retry_count, retry_details_json, valid_count,
                            failed_ids_json, warning_count, batch_error,
                            prompt_tokens, completion_tokens, thoughts_tokens, total_tokens,
                            completed_at_utc
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(entry.get("run_id") or ""),
                            int(entry.get("batch_index") or 0),
                            int(entry.get("total_batches") or 0),
                            str(entry.get("provider") or ""),
                            str(entry.get("model") or ""),
                            entry.get("prompt_sha256"),
                            entry.get("response_id"),
                            json.dumps(entry.get("report_ids") or []),
                            int(entry.get("batch_size") or 0),
                            float(entry.get("llm_duration_s") or 0.0),
                            float(entry.get("total_batch_duration_s") or 0.0),
                            float(entry.get("rows_per_sec") or 0.0),
                            int(entry.get("retry_count") or 0),
                            json.dumps(entry.get("retry_details") or []),
                            int(entry.get("valid_count") or 0),
                            json.dumps(entry.get("failed_ids") or []),
                            int(entry.get("warning_count") or 0),
                            entry.get("batch_error"),
                            int(usage.get("prompt_tokens") or 0),
                            int(usage.get("completion_tokens") or 0),
                            int(usage.get("thoughts_tokens") or 0),
                            int(usage.get("total_tokens") or 0),
                            str(entry.get("completed_at_utc") or ""),
                        ),
                    )


def get_extraction_metrics(conn: sqlite3.Connection) -> dict[str, Any]:
    """Return SQL-aggregated extraction telemetry for GET /api/metrics."""
    db_stats = get_db_stats(conn)
    run_rows = conn.execute(
        "SELECT * FROM extraction_runs ORDER BY id DESC"
    ).fetchall()
    batch_rows = conn.execute(
        "SELECT * FROM extraction_batches ORDER BY id ASC"
    ).fetchall()

    runs = [
        {
            "run_id": r["run_id"],
            "provider": r["provider"],
            "model": r["model"],
            "prompt_sha256": r["prompt_sha256"],
            "processed_reports": r["processed_reports"],
            "total_valid_in_jsonl": r["total_valid_in_jsonl"],
            "failed_count": r["failed_count"],
            "failed_ids": json.loads(r["failed_ids_json"]),
            "failed_errors": json.loads(r["failed_errors_json"]),
            "total_retries": r["total_retries"],
            "total_duration_s": r["total_duration_s"],
            "avg_batch_duration_s": r["avg_batch_duration_s"],
            "avg_seconds_per_report": r["avg_seconds_per_report"],
            "rows_per_sec": r["rows_per_sec"],
            "usage": {
                "prompt_tokens": r["prompt_tokens"],
                "completion_tokens": r["completion_tokens"],
                "thoughts_tokens": r["thoughts_tokens"],
                "total_tokens": r["total_tokens"],
            },
            "completed_at_utc": r["completed_at_utc"],
        }
        for r in run_rows
    ]

    batches = [
        {
            "run_id": b["run_id"],
            "batch_index": b["batch_index"],
            "total_batches": b["total_batches"],
            "provider": b["provider"],
            "model": b["model"],
            "prompt_sha256": b["prompt_sha256"],
            "response_id": b["response_id"],
            "report_ids": json.loads(b["report_ids_json"]),
            "batch_size": b["batch_size"],
            "llm_duration_s": b["llm_duration_s"],
            "total_batch_duration_s": b["total_batch_duration_s"],
            "rows_per_sec": b["rows_per_sec"],
            "retry_count": b["retry_count"],
            "retry_details": json.loads(b["retry_details_json"]),
            "valid_count": b["valid_count"],
            "failed_ids": json.loads(b["failed_ids_json"]),
            "warning_count": b["warning_count"],
            "batch_error": b["batch_error"],
            "usage": {
                "prompt_tokens": b["prompt_tokens"],
                "completion_tokens": b["completion_tokens"],
                "thoughts_tokens": b["thoughts_tokens"],
                "total_tokens": b["total_tokens"],
            },
            "completed_at_utc": b["completed_at_utc"],
        }
        for b in batch_rows
    ]

    agg = conn.execute(
        """
        SELECT
            COUNT(*) AS total_batches,
            COALESCE(SUM(total_batch_duration_s), 0) AS sum_batch_s,
            COALESCE(AVG(llm_duration_s), 0) AS avg_llm_s,
            COALESCE(MAX(total_batch_duration_s), 0) AS max_batch_s,
            COALESCE(MIN(total_batch_duration_s), 0) AS min_batch_s,
            COALESCE(SUM(retry_count), 0) AS sum_retries,
            COALESCE(SUM(warning_count), 0) AS sum_warnings,
            COALESCE(SUM(prompt_tokens), 0) AS sum_prompt_tokens,
            COALESCE(SUM(completion_tokens), 0) AS sum_completion_tokens,
            COALESCE(SUM(thoughts_tokens), 0) AS sum_thoughts_tokens,
            COALESCE(SUM(total_tokens), 0) AS sum_total_tokens
        FROM extraction_batches
        """
    ).fetchone()

    return {
        "dataset": db_stats,
        "has_metrics": bool(runs or batches),
        "latest_run": runs[0] if runs else None,
        "summary": {
            "total_runs": len(runs),
            "total_batches": int(agg["total_batches"] or 0),
            "total_batch_time_s": round(float(agg["sum_batch_s"] or 0.0), 2),
            "avg_llm_s": round(float(agg["avg_llm_s"] or 0.0), 2),
            "min_batch_s": round(float(agg["min_batch_s"] or 0.0), 2),
            "max_batch_s": round(float(agg["max_batch_s"] or 0.0), 2),
            "total_retries": int(agg["sum_retries"] or 0),
            "total_warnings": int(agg["sum_warnings"] or 0),
            "usage": {
                "prompt_tokens": int(agg["sum_prompt_tokens"] or 0),
                "completion_tokens": int(agg["sum_completion_tokens"] or 0),
                "thoughts_tokens": int(agg["sum_thoughts_tokens"] or 0),
                "total_tokens": int(agg["sum_total_tokens"] or 0),
            },
        },
        "runs": runs,
        "batches": batches,
    }


def get_db_stats(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT
            COUNT(*) AS total_reports,
            SUM(has_extracted) AS extracted_reports,
            SUM(CASE WHEN lat IS NOT NULL AND lon IS NOT NULL THEN 1 ELSE 0 END) AS mapped_reports,
            COUNT(DISTINCT state) AS states_count,
            MIN(date) AS min_date,
            MAX(date) AS max_date
        FROM reports
        """
    ).fetchone()
    total = int(row["total_reports"] or 0)
    mapped = int(row["mapped_reports"] or 0)
    return {
        "total_reports": total,
        "extracted_reports": int(row["extracted_reports"] or 0),
        "mapped_reports": mapped,
        "unmapped_reports": total - mapped,
        "states_count": int(row["states_count"] or 0),
        "min_date": row["min_date"],
        "max_date": row["max_date"],
    }


def serialize_report_row(row: sqlite3.Row, matched_quotes: list[str] | None = None) -> dict[str, Any]:
    """Convert a SQLite report row into a clean JSON-serializable dictionary for the API/UI."""
    damaged = json.loads(row["damaged_json"]) if row["damaged_json"] else []
    return {
        "id": row["id"],
        "state": row["state"],
        "county": row["county"],
        "date": row["date"],
        "time": row["time"],
        "lat": row["lat"],
        "lon": row["lon"],
        "has_extracted": bool(row["has_extracted"]),
        "event_type": row["event_type"],
        "event_type_quote": row["event_type_quote"],
        "deaths": row["deaths"],
        "deaths_quote": row["deaths_quote"],
        "injuries": row["injuries"],
        "injuries_quote": row["injuries_quote"],
        "property_damage_usd": row["property_damage_usd"],
        "property_damage_usd_quote": row["property_damage_usd_quote"],
        "hail_size_in": row["hail_size_in"],
        "hail_size_in_quote": row["hail_size_in_quote"],
        "wind_speed_mph": row["wind_speed_mph"],
        "wind_speed_mph_quote": row["wind_speed_mph_quote"],
        "tornado_rating": row["tornado_rating"],
        "tornado_rating_quote": row["tornado_rating_quote"],
        "damaged": damaged,
        "summary": row["summary"],
        "raw_text": row["raw_text"],
        "matched_quotes": matched_quotes or [],
    }
