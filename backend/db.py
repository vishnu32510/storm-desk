"""SQLite + FTS5 ingestion and storage layer for Storm Desk.

Joins raw metadata & full report text from `storm_reports.csv` with validated structured
extractions from `records.jsonl` into a local SQLite database with FTS5 full-text search.
Blank coordinates are strictly stored as SQL NULL so pins are never plotted at (0, 0).
"""

from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path
from typing import Any

from extraction.schema import StormRecord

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
    summary TEXT
);

CREATE TABLE IF NOT EXISTS report_damaged (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id TEXT NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    category TEXT NOT NULL,
    quote TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_reports_state ON reports(state);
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


def _source_fingerprint(csv_path: Path, jsonl_path: Path) -> str:
    csv_stat = csv_path.stat()
    jsonl_sig = "missing"
    if jsonl_path.exists():
        js = jsonl_path.stat()
        jsonl_sig = f"{js.st_size}:{int(js.st_mtime_ns)}"
    return f"csv={csv_stat.st_size}:{int(csv_stat.st_mtime_ns)}|jsonl={jsonl_sig}"


def _load_records_jsonl(jsonl_path: Path) -> dict[str, StormRecord]:
    records: dict[str, StormRecord] = {}
    if not jsonl_path.exists():
        return records
    with jsonl_path.open("r", encoding="utf-8") as f:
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
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(
    csv_path: Path,
    jsonl_path: Path,
    db_path: Path,
    force_rebuild: bool = False,
) -> dict[str, Any]:
    """Build or refresh the SQLite + FTS5 database from storm_reports.csv and records.jsonl."""
    if not csv_path.exists():
        raise FileNotFoundError(f"Missing required CSV dataset: {csv_path}")

    fingerprint = _source_fingerprint(csv_path, jsonl_path)
    conn = get_connection(db_path)
    try:
        if not force_rebuild:
            try:
                row = conn.execute(
                    "SELECT value FROM meta WHERE key = 'source_fingerprint'"
                ).fetchone()
                if row and row["value"] == fingerprint:
                    return get_db_stats(conn)
            except sqlite3.OperationalError:
                pass

        # Rebuild cleanly so deletions/edits in records.jsonl always stay in sync
        conn.executescript(
            """
            DROP TABLE IF EXISTS report_damaged;
            DROP TABLE IF EXISTS reports_fts;
            DROP TABLE IF EXISTS reports;
            DROP TABLE IF EXISTS meta;
            """
        )
        conn.executescript(SCHEMA_SQL)

        extracted_by_id = _load_records_jsonl(jsonl_path)

        with csv_path.open("r", encoding="utf-8", newline="") as f:
            csv_rows = list(csv.DictReader(f))

        with conn:
            for row in csv_rows:
                rid = row["id"]
                lat = _parse_coord(row.get("lat"))
                lon = _parse_coord(row.get("lon"))
                rec = extracted_by_id.get(rid)

                if rec is not None:
                    ef_val = rec.tornado_rating.value
                    ef_num = EF_TO_NUM.get(ef_val) if ef_val else None
                    damaged_list = [
                        {"value": item.value, "quote": item.quote} for item in rec.damaged
                    ]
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
                            damaged_json, summary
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
                            ?, ?
                        )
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
                        ),
                    )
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
                            id, state, county, date, time, lat, lon, raw_text, has_extracted
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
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
                        ),
                    )
                    summary_for_fts = ""

                conn.execute(
                    "INSERT INTO reports_fts (id, state, county, raw_text, summary) VALUES (?, ?, ?, ?, ?)",
                    (rid, row["state"], row["county"], row["text"], summary_for_fts),
                )

            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('source_fingerprint', ?)",
                (fingerprint,),
            )

        return get_db_stats(conn)
    finally:
        conn.close()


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
