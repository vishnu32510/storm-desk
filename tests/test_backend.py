"""Unit and integration tests for Storm Desk SQLite + FTS5 + FastAPI backend."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.db import get_connection, init_db
from backend.qa_engine import answer_question

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REAL_CSV = PROJECT_ROOT / "data/source/storm_reports.csv"


def _sample_records() -> list[dict]:
    """Small verified subset of real storm_reports.csv rows for deterministic backend tests."""
    return [
        {
            "id": "SD-0001",
            "event_type": {"value": "Tornado", "quote": "An EF-2 tornado"},
            "deaths": {"value": None, "quote": None},
            "injuries": {"value": None, "quote": None},
            "property_damage_usd": {"value": None, "quote": None},
            "hail_size_in": {"value": None, "quote": None},
            "wind_speed_mph": {"value": 115, "quote": "The estimated peak wind was 115 mph."},
            "tornado_rating": {"value": "EF2", "quote": "An EF-2 tornado"},
            "damaged": [
                {"value": "homes", "quote": "take the roof off of a house"},
                {"value": "farm buildings", "quote": "a barn, and completely destroyed another barn"},
            ],
            "summary": "An EF-2 tornado with 115 mph winds damaged a house and two barns in Stoddard County.",
        },
        {
            "id": "SD-0003",
            "event_type": {"value": "High Wind", "quote": "several high wind gusts peaking at 65 mph"},
            "deaths": {"value": None, "quote": None},
            "injuries": {"value": None, "quote": None},
            "property_damage_usd": {"value": None, "quote": None},
            "hail_size_in": {"value": None, "quote": None},
            "wind_speed_mph": {"value": 65, "quote": "peaking at 65 mph"},
            "tornado_rating": {"value": None, "quote": None},
            "damaged": [],
            "summary": "High wind gusts up to 65 mph caused blowing snow and highway closures at Raton Pass.",
        },
        {
            "id": "SD-0007",
            "event_type": {"value": "Thunderstorm Wind", "quote": "A severe wind event"},
            "deaths": {"value": None, "quote": None},
            "injuries": {"value": None, "quote": None},
            "property_damage_usd": {
                "value": 29813,
                "quote": "damage cost estimated for public infrastructure was $29,813.00",
            },
            "hail_size_in": {"value": None, "quote": None},
            "wind_speed_mph": {"value": 95, "quote": "highest estimated wind speed was 95 miles per hour"},
            "tornado_rating": {"value": None, "quote": None},
            "damaged": [
                {"value": "power lines", "quote": "a power pole down"},
                {"value": "farm buildings", "quote": "significant damage to a large grain bin"},
            ],
            "summary": "Severe winds up to 95 mph damaged power infrastructure and a grain bin in Jefferson County.",
        },
        {
            "id": "SD-0025",
            "event_type": {"value": "Hail", "quote": "produced a swath of hail ranging from half dollar size to golfball size"},
            "deaths": {"value": None, "quote": None},
            "injuries": {"value": 1, "quote": "One injury was noted"},
            "property_damage_usd": {"value": None, "quote": None},
            "hail_size_in": {"value": 1.75, "quote": "golfball size"},
            "wind_speed_mph": {"value": None, "quote": None},
            "tornado_rating": {"value": None, "quote": None},
            "damaged": [],
            "summary": "A supercell produced up to golfball-size hail across Amarillo, injuring one person.",
        },
        {
            "id": "SD-0026",
            "event_type": {"value": "Hail", "quote": "a swath of extremely large hail"},
            "deaths": {"value": None, "quote": None},
            "injuries": {"value": None, "quote": None},
            "property_damage_usd": {"value": None, "quote": None},
            "hail_size_in": {"value": 5.2, "quote": "largest hail size measured was 5.20 inches in diameter"},
            "wind_speed_mph": {"value": None, "quote": None},
            "tornado_rating": {"value": None, "quote": None},
            "damaged": [],
            "summary": "Extremely large hail up to 5.20 inches in diameter fell across Floyd County with no damage reported.",
        },
        {
            "id": "SD-0033",
            "event_type": {"value": "Thunderstorm Wind", "quote": "Outflow winds from a thunderstorm"},
            "deaths": {"value": 2, "quote": "leading to two fatalities"},
            "injuries": {"value": None, "quote": None},
            "property_damage_usd": {"value": None, "quote": None},
            "hail_size_in": {"value": None, "quote": None},
            "wind_speed_mph": {"value": 55.2, "quote": "39 to 48 knots"},
            "tornado_rating": {"value": None, "quote": None},
            "damaged": [{"value": "other", "quote": "a crane collapsed at the new Cape Canaveral hospital construction site"}],
            "summary": "Thunderstorm outflow winds up to 48 knots caused a crane collapse and two fatalities in Brevard County.",
        },
        {
            "id": "SD-0221",
            "event_type": {"value": "Tornado", "quote": "A small tornado briefly touched down"},
            "deaths": {"value": None, "quote": None},
            "injuries": {"value": None, "quote": None},
            "property_damage_usd": {"value": 500000, "quote": "an estimated $500 thousand in damage"},
            "hail_size_in": {"value": None, "quote": None},
            "wind_speed_mph": {"value": None, "quote": None},
            "tornado_rating": {"value": None, "quote": None},
            "damaged": [{"value": "businesses", "quote": "lifting the sheet metal roof of a warehouse"}],
            "summary": "A brief tornado damaged a warehouse roof in Hidalgo County with an estimated $500,000 in damage.",
        },
        {
            "id": "SD-0038",
            "event_type": {"value": "Flash Flood", "quote": "flash flooding"},
            "deaths": {"value": None, "quote": None},
            "injuries": {"value": None, "quote": None},
            "property_damage_usd": {"value": 25000000, "quote": "$25 million"},
            "hail_size_in": {"value": None, "quote": None},
            "wind_speed_mph": {"value": None, "quote": None},
            "tornado_rating": {"value": None, "quote": None},
            "damaged": [],
            "summary": "Severe flash flooding caused an estimated $25 million in public property and infrastructure damage.",
        },
    ]


@pytest.fixture()
def test_db(tmp_path: Path) -> tuple[Path, Path]:
    jsonl_path = tmp_path / "records.jsonl"
    with jsonl_path.open("w", encoding="utf-8") as f:
        for rec in _sample_records():
            f.write(json.dumps(rec) + "\n")
    db_path = tmp_path / "storm_desk.db"
    stats = init_db(csv_path=REAL_CSV, jsonl_path=jsonl_path, db_path=db_path, force_rebuild=True)
    assert stats["total_reports"] == 300
    assert stats["extracted_reports"] == len(_sample_records())
    assert stats["mapped_reports"] == 197
    assert stats["unmapped_reports"] == 103
    return jsonl_path, db_path


def test_blank_coordinates_stored_as_null(test_db: tuple[Path, Path]) -> None:
    _, db_path = test_db
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT lat, lon FROM reports WHERE id = 'SD-0003'").fetchone()
        assert row["lat"] is None
        assert row["lon"] is None
        row_mapped = conn.execute("SELECT lat, lon FROM reports WHERE id = 'SD-0001'").fetchone()
        assert row_mapped["lat"] == pytest.approx(37.0264)
        assert row_mapped["lon"] == pytest.approx(-89.7649)
    finally:
        conn.close()


def test_deterministic_analytical_math_and_quotes(test_db: tuple[Path, Path]) -> None:
    _, db_path = test_db
    conn = get_connection(db_path)
    try:
        # Sum + max property damage across all reports (25,000,000 + 500,000 + 29,813 = 25,529,813)
        res = answer_question(
            conn,
            "What is the total reported property damage and which storm had the highest?",
            use_llm=False,
        )
        assert res["not_in_data"] is False
        assert res["mode"] == "analytical"
        assert res["stats"]["sum"] == 25529813
        assert res["stats"]["max_report_id"] == "SD-0038"
        assert "$25,529,813" in res["answer"]
        assert len(res["sources"]) == 3
        for src in res["sources"]:
            row = conn.execute("SELECT raw_text FROM reports WHERE id = ?", (src["report_id"],)).fetchone()
            assert src["quote"] in row["raw_text"]

        # Largest hail size in Texas -> only winning SD-0026 (5.2 in)
        hail_res = answer_question(conn, "What was the largest hail size in Texas?", use_llm=False)
        assert hail_res["not_in_data"] is False
        assert hail_res["stats"]["max"] == pytest.approx(5.2)
        assert "SD-0026" in hail_res["answer"]
        assert [r["id"] for r in hail_res["reports"]] == ["SD-0026"]
        assert len(hail_res["sources"]) == 1

        # Total deaths -> SD-0033 (2)
        death_res = answer_question(conn, "How many total deaths were reported?", use_llm=False)
        assert death_res["stats"]["sum"] == 2
        assert death_res["sources"][0]["report_id"] == "SD-0033"
        assert death_res["sources"][0]["quote"] == "leading to two fatalities"
    finally:
        conn.close()


def test_fts5_retrieval_returns_exact_verbatim_snippets(test_db: tuple[Path, Path]) -> None:
    _, db_path = test_db
    conn = get_connection(db_path)
    try:
        res = answer_question(
            conn,
            "Show me reports mentioning crane collapse",
            use_llm=False,
        )
        assert res["not_in_data"] is False
        assert res["mode"] == "retrieval"
        report_ids = [r["id"] for r in res["reports"]]
        assert "SD-0033" in report_ids
        assert len(res["sources"]) >= 1
        for src in res["sources"]:
            row = conn.execute("SELECT raw_text FROM reports WHERE id = ?", (src["report_id"],)).fetchone()
            assert src["quote"] in row["raw_text"]

        # Retrieval with structured has_deaths filter cites deaths_quote directly
        from backend.planner import QueryFilters, QueryPlan
        from backend.qa_engine import _execute_retrieval

        death_ret = _execute_retrieval(
            conn,
            QueryPlan(mode="retrieval", filters=QueryFilters(has_deaths=True)),
        )
        assert death_ret["not_in_data"] is False
        assert [r["id"] for r in death_ret["reports"]] == ["SD-0033"]
        assert death_ret["sources"][0]["field"] == "deaths"
        assert death_ret["sources"][0]["quote"] == "leading to two fatalities"
    finally:
        conn.close()


def test_unanswerable_and_missing_data_refusals(test_db: tuple[Path, Path]) -> None:
    _, db_path = test_db
    conn = get_connection(db_path)
    try:
        r1 = answer_question(conn, "Which insurance carrier paid the most claims?", use_llm=False)
        assert r1["not_in_data"] is True
        assert r1["mode"] == "unanswerable"
        assert "Not in the data" in r1["answer"]

        r2 = answer_question(conn, "What is the total property damage in Hawaii?", use_llm=False)
        assert r2["not_in_data"] is True
        assert "Not in the data" in r2["answer"]
    finally:
        conn.close()


def test_fastapi_endpoints(test_db: tuple[Path, Path]) -> None:
    jsonl_path, db_path = test_db
    app = create_app(csv_path=REAL_CSV, jsonl_path=jsonl_path, db_path=db_path)
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        body = health.json()
        assert body["status"] == "ok"
        assert body["total_reports"] == 300
        assert body["mapped_reports"] == 197

        rep = client.get("/api/reports/SD-0001")
        assert rep.status_code == 200
        assert rep.json()["tornado_rating"] == "EF2"

        missing = client.get("/api/reports/SD-9999")
        assert missing.status_code == 404

        ask = client.post("/api/ask", json={"question": "Show me reports where trees fell onto houses or vehicles"})
        assert ask.status_code == 200
        ask_body = ask.json()
        assert ask_body["not_in_data"] is False
        assert ask_body["map_stats"]["total_matching"] > 0
        assert len(ask_body["sources"]) > 0


def test_parse_json_response_supports_query_plan_objects() -> None:
    from extraction.extract import _parse_json_response

    plan_json = '{"mode": "analytical", "operation": "max", "metric": "hail_size_in", "filters": {"state": "Texas"}}'
    parsed = _parse_json_response(plan_json, expect_records=False)
    assert parsed["mode"] == "analytical"
    assert parsed["metric"] == "hail_size_in"


def test_partial_coverage_note_in_analytical_and_breakdown(test_db: tuple[Path, Path]) -> None:
    _, db_path = test_db
    conn = get_connection(db_path)
    try:
        # Partial coverage (8/300 extracted) is surfaced on analytical answers too
        res = answer_question(conn, "What is the total reported property damage?", use_llm=False)
        assert "8 of 300 extracted records" in res["answer"]
        assert res["stats"]["sum"] == 25529813

        # SQL AVG check across the 3 reports with wind speed (115, 65, 95, 55.2 -> avg 82.55)
        avg_res = answer_question(conn, "What is the average wind speed?", use_llm=False)
        assert avg_res["stats"]["avg"] == pytest.approx(82.55)
        assert "8 of 300 extracted records" in avg_res["answer"]

        # Unified GROUP BY breakdown (SD-0038 $25M + SD-0221 $500k in Texas = $25.5M)
        grp_res = answer_question(conn, "Which state had the most property damage?", use_llm=False)
        assert grp_res["not_in_data"] is False
        assert grp_res["stats"]["breakdown"][0]["grp"] == "Texas"
        assert grp_res["stats"]["breakdown"][0]["agg_val"] == 25500000
    finally:
        conn.close()


def test_uses_extracted_fields_flag() -> None:
    from backend.planner import QueryFilters, QueryPlan

    assert QueryFilters().uses_extracted_fields() is False
    assert QueryFilters(state="Texas", text_terms=["tree"]).uses_extracted_fields() is False
    assert QueryFilters(has_deaths=True).uses_extracted_fields() is True
    assert QueryPlan(mode="analytical", operation="count", metric="reports").uses_extracted_fields() is False
    assert QueryPlan(mode="analytical", operation="sum", metric="deaths").uses_extracted_fields() is True


def test_metrics_jsonl_ingested_into_sqlite_and_served(tmp_path: Path) -> None:
    jsonl_path = tmp_path / "records.jsonl"
    jsonl_path.write_text(json.dumps(_sample_records()[0]) + "\n", encoding="utf-8")
    metrics_path = tmp_path / "extraction_runs.jsonl"
    metrics_entries = [
        {
            "type": "batch",
            "run_id": "20261218T180000Z",
            "batch_index": 1,
            "total_batches": 1,
            "provider": "gemini",
            "model": "gemini-4-helium",
            "prompt_sha256": "abc123def456",
            "response_id": "resp-1",
            "report_ids": ["SD-0001"],
            "batch_size": 1,
            "llm_duration_s": 2.1,
            "total_batch_duration_s": 2.15,
            "rows_per_sec": 0.465,
            "retry_count": 1,
            "retry_details": [
                {
                    "report_id": "SD-0001",
                    "attempt": 1,
                    "trigger_errors": ["quote capitalization mismatch"],
                    "resolved": True,
                }
            ],
            "valid_count": 1,
            "failed_ids": [],
            "warning_count": 0,
            "batch_error": None,
            "usage": {
                "prompt_tokens": 1200,
                "completion_tokens": 300,
                "thoughts_tokens": 150,
                "total_tokens": 1650,
            },
            "completed_at_utc": "2026-12-18T18:00:02Z",
        },
        {
            "type": "run_summary",
            "run_id": "20261218T180000Z",
            "provider": "gemini",
            "model": "gemini-4-helium",
            "prompt_sha256": "abc123def456",
            "processed_reports": 1,
            "total_valid_in_jsonl": 1,
            "failed_ids": [],
            "failed_errors": {},
            "total_retries": 1,
            "total_duration_s": 2.15,
            "avg_batch_duration_s": 2.15,
            "avg_seconds_per_report": 2.15,
            "rows_per_sec": 0.465,
            "total_tokens": {
                "prompt_tokens": 1200,
                "completion_tokens": 300,
                "thoughts_tokens": 150,
                "total_tokens": 1650,
            },
            "completed_at_utc": "2026-12-18T18:00:02Z",
        },
    ]
    metrics_path.write_text("\n".join(json.dumps(e) for e in metrics_entries) + "\n", encoding="utf-8")
    db_path = tmp_path / "storm_desk.db"

    app = create_app(
        csv_path=REAL_CSV,
        jsonl_path=jsonl_path,
        db_path=db_path,
        metrics_path=metrics_path,
    )
    with TestClient(app) as client:
        res = client.get("/api/metrics")
        assert res.status_code == 200
        body = res.json()
        assert body["has_metrics"] is True
        assert body["latest_run"]["model"] == "gemini-4-helium"
        assert body["summary"]["total_retries"] == 1
        assert body["summary"]["usage"]["thoughts_tokens"] == 150
        assert len(body["batches"]) == 1
        assert body["batches"][0]["retry_details"][0]["resolved"] is True

        spa = client.get("/metrics")
        assert spa.status_code == 200
        assert "Storm Desk" in spa.text


def test_unknown_event_type_null_filter(test_db: tuple[Path, Path]) -> None:
    _, db_path = test_db
    conn = get_connection(db_path)
    try:
        # Insert an extracted row with event_type=NULL and deaths=1 (like SD-0091)
        conn.execute(
            "UPDATE reports SET has_extracted = 1, event_type = NULL, deaths = 1, "
            "deaths_quote = 'A man was found dead' WHERE id = 'SD-0091'"
        )
        conn.commit()

        res = answer_question(conn, "death of unknown event", use_llm=False)
        assert res["not_in_data"] is False
        assert [r["id"] for r in res["reports"]] == ["SD-0091"]
        assert res["sources"][0]["field"] == "deaths"
        assert res["sources"][0]["quote"] == "A man was found dead"
    finally:
        conn.close()


def test_adk_readonly_sql_sandbox_blocks_writes(test_db: tuple[Path, Path]) -> None:
    from backend.qa.adk_agent import open_readonly_connection, validate_readonly_sql

    _, db_path = test_db
    for bad_sql in [
        "DELETE FROM reports",
        "DROP TABLE reports",
        "UPDATE reports SET deaths = 99",
        "INSERT INTO meta VALUES ('x', 'y')",
        "PRAGMA table_info(reports)",
        "SELECT 1; DELETE FROM reports",
    ]:
        with pytest.raises(ValueError):
            validate_readonly_sql(bad_sql)

    # Even if someone bypassed string validation, C-level SQLite authorizer denies writes
    ro_conn = open_readonly_connection(db_path)
    try:
        assert ro_conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0] == 300
        with pytest.raises(Exception):
            ro_conn.execute("DELETE FROM reports WHERE id = 'SD-0001'")
    finally:
        ro_conn.close()


def test_adk_tools_and_session_endpoints(test_db: tuple[Path, Path]) -> None:
    from backend.qa.adk_agent import (
        _TurnContext,
        _build_grounding_from_sqlite,
        _turn_ctx_var,
        run_readonly_sql,
        search_reports_fts,
        select_citations,
    )

    jsonl_path, db_path = test_db
    ctx = _TurnContext(db_path=db_path)
    token = _turn_ctx_var.set(ctx)
    try:
        sql_res = run_readonly_sql("SELECT id, deaths FROM reports WHERE deaths > 0 ORDER BY deaths DESC")
        assert sql_res["ok"] is True
        assert sql_res["rows"][0]["id"] == "SD-0033"

        bad_res = run_readonly_sql("DROP TABLE reports")
        assert bad_res["ok"] is False

        fts_res = search_reports_fts(["crane", "collapse"], match_mode="all")
        assert fts_res["ok"] is True
        assert any(m["id"] == "SD-0033" for m in fts_res["matches"])

        sel_res = select_citations(["SD-0033"], cited_field="deaths", not_in_data=False)
        assert sel_res["ok"] is True
        assert ctx.selected_report_ids == ["SD-0033"]

        citations, serialized, _ = _build_grounding_from_sqlite(db_path, ["SD-0033"], "deaths", [])
        assert len(citations) == 1
        assert citations[0].quote == "leading to two fatalities"
        assert serialized[0]["id"] == "SD-0033"
    finally:
        _turn_ctx_var.reset(token)

    app = create_app(csv_path=REAL_CSV, jsonl_path=jsonl_path, db_path=db_path)
    with TestClient(app) as client:
        # Guardrail refusal works in ADK engine without external network call
        res = client.post(
            "/api/ask",
            json={
                "question": "Which insurance carrier paid the most claims?",
                "engine": "adk",
                "session_id": "test-session-1",
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["not_in_data"] is True
        assert body["mode"] == "unanswerable"
        assert body["session_id"] == "test-session-1"

        cleared = client.delete("/api/sessions/test-session-1")
        assert cleared.status_code == 200
        assert cleared.json()["status"] == "cleared"

        # Stateless single-query mode ("planner") shares the same guardrail + returns session_id=None
        single = client.post(
            "/api/ask",
            json={
                "question": "Which insurance carrier paid the most claims?",
                "engine": "planner",
            },
        )
        assert single.status_code == 200
        s_body = single.json()
        assert s_body["not_in_data"] is True
        assert s_body["session_id"] is None


def test_incremental_db_upsert_sync(tmp_path: Path) -> None:
    """Verify init_db incrementally upserts changed/added rows and removes deleted rows."""
    import csv as csv_mod

    csv_path = tmp_path / "mini.csv"
    jsonl_path = tmp_path / "mini_records.jsonl"
    db_path = tmp_path / "mini.db"

    fieldnames = ["id", "state", "county", "date", "time", "lat", "lon", "text"]
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        w = csv_mod.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerow({
            "id": "SD-0001", "state": "Texas", "county": "Travis",
            "date": "2025-05-01", "time": "12:00", "lat": "30.26", "lon": "-97.74",
            "text": "Large hail reported in Austin.",
        })
        w.writerow({
            "id": "SD-0002", "state": "Florida", "county": "Brevard",
            "date": "2025-06-01", "time": "14:00", "lat": "", "lon": "",
            "text": "Strong wind gusts downed trees.",
        })
    jsonl_path.write_text("", encoding="utf-8")

    stats1 = init_db(csv_path, jsonl_path, db_path)
    assert stats1["total_reports"] == 2
    assert stats1["extracted_reports"] == 0

    # Add an extracted record for SD-0001 and a 3rd CSV row SD-0003, while dropping SD-0002
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        w = csv_mod.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerow({
            "id": "SD-0001", "state": "Texas", "county": "Travis",
            "date": "2025-05-01", "time": "12:00", "lat": "30.26", "lon": "-97.74",
            "text": "Large hail reported in Austin.",
        })
        w.writerow({
            "id": "SD-0003", "state": "Ohio", "county": "Franklin",
            "date": "2025-07-01", "time": "15:00", "lat": "39.96", "lon": "-83.00",
            "text": "Flash flooding closed highways.",
        })
    rec1 = {
        "id": "SD-0001",
        "event_type": {"value": "Hail", "quote": "Large hail"},
        "deaths": {"value": None, "quote": None},
        "injuries": {"value": None, "quote": None},
        "property_damage_usd": {"value": None, "quote": None},
        "hail_size_in": {"value": None, "quote": None},
        "wind_speed_mph": {"value": None, "quote": None},
        "tornado_rating": {"value": None, "quote": None},
        "damaged": [],
        "summary": "Large hail was reported in Austin.",
    }
    jsonl_path.write_text(json.dumps(rec1) + "\n", encoding="utf-8")

    stats2 = init_db(csv_path, jsonl_path, db_path)
    assert stats2["total_reports"] == 2
    assert stats2["extracted_reports"] == 1
    conn = get_connection(db_path)
    try:
        ids = [r["id"] for r in conn.execute("SELECT id FROM reports ORDER BY id").fetchall()]
        assert ids == ["SD-0001", "SD-0003"]
        fts_hits = [
            r["id"]
            for r in conn.execute("SELECT id FROM reports_fts WHERE reports_fts MATCH 'highways'").fetchall()
        ]
        assert fts_hits == ["SD-0003"]
    finally:
        conn.close()


def test_models_catalog_discovery_providers(monkeypatch: pytest.MonkeyPatch, test_db: tuple[Path, Path]) -> None:
    from adk_app.storm_desk_agent import providers as prov_mod

    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gem-key")
    monkeypatch.setenv("GEMINI_QA_MODEL", "gemini-3.1-flash-lite")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setattr(
        prov_mod,
        "ping_ollama_models",
        lambda base_url=None, timeout=0.6: [{"id": "qwen2.5:14b", "label": "qwen2.5:14b"}],
    )

    jsonl_path, db_path = test_db
    app = create_app(csv_path=REAL_CSV, jsonl_path=jsonl_path, db_path=db_path)
    with TestClient(app) as client:
        res = client.get("/api/models")
        assert res.status_code == 200
        body = res.json()
        assert body["default_provider"] == "gemini"
        assert body["default_model"] == "gemini-3.1-flash-lite"
        ids = [p["id"] for p in body["providers"]]
        assert ids == ["gemini", "groq", "ollama"]
        gem_models = [m["id"] for m in body["providers"][0]["models"]]
        assert "gemini-3.1-flash-lite" in gem_models
        assert "gemini-helium" in gem_models
        assert body["providers"][2]["models"][0]["id"] == "qwen2.5:14b"


def test_direct_agent_dispatch_and_guardrail(test_db: tuple[Path, Path]) -> None:
    import asyncio
    from adk_app.storm_desk_agent.tools import TurnContext, turn_ctx_var
    from backend.qa.direct_agent import _dispatch_tool, answer_question_direct

    _, db_path = test_db
    ctx = TurnContext(db_path=db_path)
    tok = turn_ctx_var.set(ctx)
    try:
        res = _dispatch_tool("run_readonly_sql", {"sql": "SELECT id FROM reports WHERE deaths > 0"})
        assert res["ok"] is True
        assert res["rows"][0]["id"] == "SD-0033"
        bad = _dispatch_tool("unknown_tool", {})
        assert bad["ok"] is False
    finally:
        turn_ctx_var.reset(tok)

    refusal = asyncio.run(
        answer_question_direct(db_path, "Which insurance carrier paid the most claims?")
    )
    assert refusal["not_in_data"] is True
    assert refusal["planner_used"].startswith("direct:guardrail")
    assert refusal["session_id"] is None


def test_directory_of_multiple_csvs_auto_ingested(tmp_path: Path) -> None:
    """Dropping any *.csv files into a source directory works without renaming."""
    import csv as csv_mod
    from extraction.extract import _iter_csv_batches

    src_dir = tmp_path / "source"
    src_dir.mkdir()
    fieldnames = ["id", "state", "county", "date", "time", "lat", "lon", "text"]

    for fname, rid, state, text in [
        ("batch_alpha.csv", "SD-1001", "Texas", "Quarter size hail fell near Dallas."),
        ("any_other_name.csv", "SD-1002", "Ohio", "Tornado damaged two barns near Columbus."),
    ]:
        with (src_dir / fname).open("w", encoding="utf-8", newline="") as f:
            w = csv_mod.DictWriter(f, fieldnames=fieldnames)
            w.writeheader()
            w.writerow({
                "id": rid, "state": state, "county": "Test",
                "date": "2025-05-01", "time": "12:00", "lat": "32.7", "lon": "-96.8",
                "text": text,
            })

    batches = list(_iter_csv_batches(src_dir, skip_ids=set(), batch_size=10))
    assert [r["id"] for b in batches for r in b] == ["SD-1002", "SD-1001"]

    jsonl_path = tmp_path / "records.jsonl"
    jsonl_path.write_text("", encoding="utf-8")
    db_path = tmp_path / "multi.db"
    stats = init_db(src_dir, jsonl_path, db_path)
    assert stats["total_reports"] == 2


def test_ask_rate_limiter_enforces_per_minute_and_daily_caps(
    monkeypatch: pytest.MonkeyPatch,
    test_db: tuple[Path, Path],
) -> None:
    """POST /api/ask returns HTTP 429 when per-IP/minute or daily global cap is exceeded."""
    jsonl_path, db_path = test_db
    monkeypatch.setenv("ASK_RATE_LIMIT_IN_TESTS", "1")
    monkeypatch.setenv("ASK_RATE_LIMIT_PER_MIN", "2")
    monkeypatch.setenv("ASK_DAILY_GLOBAL_LIMIT", "3")

    app = create_app(csv_path=REAL_CSV, jsonl_path=jsonl_path, db_path=db_path)
    with TestClient(app) as client:
        # 2 requests from IP A pass, 3rd hits per-minute cap
        for _ in range(2):
            r = client.post(
                "/api/ask",
                json={"question": "What will the weather be in Texas tomorrow?", "engine": "planner"},
                headers={"X-Forwarded-For": "1.2.3.4"},
            )
            assert r.status_code == 200
        r3 = client.post(
            "/api/ask",
            json={"question": "What will the weather be in Texas tomorrow?", "engine": "planner"},
            headers={"X-Forwarded-For": "1.2.3.4"},
        )
        assert r3.status_code == 429
        assert "Retry-After" in r3.headers

        # 1 request from IP B passes (total daily = 3), next hits daily global cap
        r_b1 = client.post(
            "/api/ask",
            json={"question": "What will the weather be in Texas tomorrow?", "engine": "planner"},
            headers={"X-Forwarded-For": "5.6.7.8"},
        )
        assert r_b1.status_code == 200
        r_b2 = client.post(
            "/api/ask",
            json={"question": "What will the weather be in Texas tomorrow?", "engine": "planner"},
            headers={"X-Forwarded-For": "5.6.7.8"},
        )
        assert r_b2.status_code == 429
        assert "Daily query limit" in r_b2.json()["detail"]
