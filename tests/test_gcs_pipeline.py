"""Tests for GCS shard ingestion, /internal/sync, and /internal/pubsub-ingest."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.slack import notify_extraction_complete, notify_single_query_result
from extraction.extract import _load_existing_ids, _resolve_shard_target


def _make_record(rid: str, summary: str, event: str, quote: str) -> str:
    return json.dumps(
        {
            "id": rid,
            "event_type": {"value": event, "quote": quote},
            "deaths": {"value": None, "quote": None},
            "injuries": {"value": None, "quote": None},
            "property_damage_usd": {"value": None, "quote": None},
            "hail_size_in": {"value": None, "quote": None},
            "wind_speed_mph": {"value": None, "quote": None},
            "tornado_rating": {"value": None, "quote": None},
            "damaged": [],
            "summary": summary,
        }
    )


def test_shard_target_resolution(tmp_path: Path) -> None:
    single = tmp_path / "records.jsonl"
    out_single, is_dir_single = _resolve_shard_target(single, "storm_reports", "20261218T200000Z")
    assert out_single == single
    assert is_dir_single is False

    shard_dir = tmp_path / "out_shards"
    out_shard, is_dir_shard = _resolve_shard_target(shard_dir, "extra_2026", "20261218T200000Z")
    assert is_dir_shard is True
    assert out_shard == shard_dir / "extra_2026_20261218T200000Z.jsonl"


def test_internal_sync_loads_new_csv_and_jsonl_shards(tmp_path: Path, monkeypatch) -> None:
    raw_dir = tmp_path / "raw"
    out_dir = tmp_path / "out"
    metrics_dir = tmp_path / "metrics"
    db_path = tmp_path / "storm_desk.db"
    raw_dir.mkdir()
    out_dir.mkdir()
    metrics_dir.mkdir()

    (raw_dir / "batch1.csv").write_text(
        "id,state,county,date,time,lat,lon,text\n"
        'SD-9001,Texas,Travis,2025-05-01,14:00,30.26,-97.74,"A tornado touched down near Austin."\n',
        encoding="utf-8",
    )
    (out_dir / "records.jsonl").write_text(
        _make_record("SD-9001", "A tornado touched down near Austin.", "Tornado", "tornado") + "\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("INTERNAL_SYNC_TOKEN", "test-sync-secret")
    app = create_app(csv_path=raw_dir, jsonl_path=out_dir, db_path=db_path, metrics_path=metrics_dir)

    with TestClient(app) as client:
        # Initial state: 1 report
        health = client.get("/api/health").json()
        assert health["total_reports"] == 1
        assert health["extracted_reports"] == 1

        # Unauthorized sync rejected
        assert client.post("/internal/sync").status_code == 401
        assert client.post("/internal/sync", headers={"X-Internal-Sync-Token": "wrong"}).status_code == 401

        # Drop a second CSV + second immutable JSONL shard into the mounted directories
        (raw_dir / "batch2.csv").write_text(
            "id,state,county,date,time,lat,lon,text\n"
            'SD-9002,Florida,Miami-Dade,2025-06-15,18:30,25.76,-80.19,"Flash flood waters flooded streets."\n',
            encoding="utf-8",
        )
        (out_dir / "batch2_20261218T200500Z.jsonl").write_text(
            _make_record("SD-9002", "Flash flood waters flooded streets.", "Flash Flood", "Flash flood") + "\n",
            encoding="utf-8",
        )

        # Existing ID collector sees both shards
        assert _load_existing_ids(out_dir) == {"SD-9001", "SD-9002"}

        # Trigger live zero-redeploy sync
        sync_resp = client.post(
            "/internal/sync",
            headers={"X-Internal-Sync-Token": "test-sync-secret"},
        )
        assert sync_resp.status_code == 200
        data = sync_resp.json()
        assert data["status"] == "synced"
        assert data["total_reports"] == 2
        assert data["extracted_reports"] == 2

        # New report is immediately queryable
        rep = client.get("/api/reports/SD-9002")
        assert rep.status_code == 200
        assert rep.json()["event_type"] == "Flash Flood"


def test_pubsub_ingest_filters_and_triggers_job(tmp_path: Path, monkeypatch) -> None:
    raw_dir = tmp_path / "raw"
    out_dir = tmp_path / "out"
    raw_dir.mkdir()
    out_dir.mkdir()
    (raw_dir / "seed.csv").write_text(
        "id,state,county,date,time,lat,lon,text\n"
        'SD-9001,Texas,Travis,2025-05-01,14:00,30.26,-97.74,"A tornado touched down."\n',
        encoding="utf-8",
    )

    monkeypatch.setenv("INTERNAL_SYNC_TOKEN", "test-sync-secret")
    monkeypatch.setenv("GCS_DATA_BUCKET", "storm-desk-data-261218")
    app = create_app(csv_path=raw_dir, jsonl_path=out_dir, db_path=tmp_path / "db.sqlite")
    headers = {"X-Internal-Sync-Token": "test-sync-secret"}

    with TestClient(app) as client:
        # Non-raw/ prefix ignored (prevents infinite loops when out/ shards are written)
        resp_out = client.post(
            "/internal/pubsub-ingest",
            headers=headers,
            json={
                "message": {
                    "attributes": {
                        "eventType": "OBJECT_FINALIZE",
                        "bucketId": "storm-desk-data-261218",
                        "objectId": "out/records.jsonl",
                    }
                }
            },
        )
        assert resp_out.status_code == 200
        assert resp_out.json()["status"] == "ignored"

        # Non-CSV inside raw/ ignored
        resp_txt = client.post(
            "/internal/pubsub-ingest",
            headers=headers,
            json={
                "message": {
                    "attributes": {
                        "eventType": "OBJECT_FINALIZE",
                        "bucketId": "storm-desk-data-261218",
                        "objectId": "raw/notes.txt",
                    }
                }
            },
        )
        assert resp_txt.status_code == 200
        assert resp_txt.json()["status"] == "ignored"

        # Valid raw/*.csv triggers Cloud Run extraction job
        with patch(
            "backend.app._trigger_cloud_run_extract_job",
            return_value={"job": "storm-desk-extract-gcs", "execution": "exec-123"},
        ) as mock_trigger:
            resp_ok = client.post(
                "/internal/pubsub-ingest",
                headers=headers,
                json={
                    "message": {
                        "attributes": {
                            "eventType": "OBJECT_FINALIZE",
                            "bucketId": "storm-desk-data-261218",
                            "objectId": "raw/new_batch_2026.csv",
                        }
                    }
                },
            )
            assert resp_ok.status_code == 202
            body = resp_ok.json()
            assert body["status"] == "triggered"
            assert body["object"] == "raw/new_batch_2026.csv"
            assert body["execution"] == "exec-123"
            mock_trigger.assert_called_once_with("raw/new_batch_2026.csv")


def test_slack_notification_formatting_and_dispatch(tmp_path: Path) -> None:
    posted: list[dict] = []

    class _FakeResp:
        def raise_for_status(self) -> None:
            return None

    def _fake_post(url: str, json: dict, timeout: float):
        posted.append({"url": url, "json": json, "timeout": timeout})
        return _FakeResp()

    with patch("backend.slack.httpx.post", side_effect=_fake_post):
        ok_ext = notify_extraction_complete(
            source="raw/extra.csv",
            total_valid=301,
            failed_ids=[],
            synced=True,
            provider="gemini",
            model="gemini-3.1-flash-lite",
            public_url="https://example.run.app",
            webhook_url="https://hooks.slack.com/services/T00/B00/XXXX",
        )
        ok_qa = notify_single_query_result(
            "How many hail reports?",
            {
                "answer": "There are 25 hail reports.",
                "planner_used": "direct:gemini (gemini-3.1-flash-lite)",
                "reports": [{"id": "SD-0025"}],
                "sources": [{"report_id": "SD-0025", "quote": "golfball size"}],
            },
            public_url="https://example.run.app",
            webhook_url="https://hooks.slack.com/services/T00/B00/XXXX",
        )

    assert ok_ext is True
    assert ok_qa is True
    assert len(posted) == 2
    assert "raw/extra.csv" in posted[0]["json"]["text"]
    assert "Live SQLite synced" in posted[0]["json"]["text"]
    assert "How many hail reports?" in posted[1]["json"]["text"]
    assert "SD-0025" in posted[1]["json"]["text"]


def test_single_query_api_schedules_slack_notification(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw"
    out_dir = tmp_path / "out"
    raw_dir.mkdir()
    out_dir.mkdir()
    (raw_dir / "seed.csv").write_text(
        "id,state,county,date,time,lat,lon,text\n"
        'SD-9001,Texas,Travis,2025-05-01,14:00,30.26,-97.74,"A tornado touched down near Austin."\n',
        encoding="utf-8",
    )
    (out_dir / "records.jsonl").write_text(
        _make_record("SD-9001", "A tornado touched down near Austin.", "Tornado", "tornado") + "\n",
        encoding="utf-8",
    )

    app = create_app(csv_path=raw_dir, jsonl_path=out_dir, db_path=tmp_path / "db.sqlite")
    fake_answer = {
        "answer": "Found 1 tornado report: SD-9001.",
        "planner_used": "direct:gemini (gemini-3.1-flash-lite)",
        "sources": [{"id": "SD-9001", "quote": "tornado"}],
        "reports": [{"id": "SD-9001"}],
        "map_stats": {"total_matching": 1, "mapped_count": 1, "unmapped_count": 0},
        "stats": {},
    }

    with (
        patch("backend.app.answer_question_direct", return_value=fake_answer),
        patch("backend.app.notify_single_query_result") as mock_slack,
        TestClient(app) as client,
    ):
        resp = client.post("/api/ask", json={"question": "Show tornado reports", "engine": "planner"})
        assert resp.status_code == 200
        mock_slack.assert_called_once()
        args, _ = mock_slack.call_args
        assert args[0] == "Show tornado reports"
        assert args[1]["answer"] == fake_answer["answer"]


def test_billing_killswitch_threshold_and_auth(tmp_path: Path, monkeypatch) -> None:
    import base64

    raw_dir = tmp_path / "raw"
    out_dir = tmp_path / "out"
    raw_dir.mkdir()
    out_dir.mkdir()
    (raw_dir / "seed.csv").write_text(
        "id,state,county,date,time,lat,lon,text\n"
        'SD-9001,Texas,Travis,2025-05-01,14:00,30.26,-97.74,"A tornado touched down."\n',
        encoding="utf-8",
    )
    (out_dir / "records.jsonl").write_text(
        _make_record("SD-9001", "A tornado touched down.", "Tornado", "tornado") + "\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("INTERNAL_SYNC_TOKEN", "test-billing-token")
    monkeypatch.setenv("GCP_PROJECT_ID", "storm-desk-261218")
    app = create_app(csv_path=raw_dir, jsonl_path=out_dir, db_path=tmp_path / "db.sqlite")

    def _envelope(cost: float, budget: float) -> dict:
        raw = json.dumps({
            "budgetDisplayName": "Storm Desk $1 Monthly Alert",
            "costAmount": cost,
            "budgetAmount": budget,
            "currencyCode": "USD",
        }).encode("utf-8")
        return {"message": {"data": base64.b64encode(raw).decode("ascii")}}

    with (
        patch("backend.app._disable_gcp_project_billing", return_value={"billing_enabled": False, "already_disabled": False}) as mock_disable,
        patch("backend.app.notify_billing_alert"),
        TestClient(app) as client,
    ):
        # 1. Unauthorized rejected
        r_unauth = client.post("/internal/billing-killswitch", json=_envelope(1.5, 1.0))
        assert r_unauth.status_code == 401
        mock_disable.assert_not_called()

        # 2. Below threshold (50%) -> does NOT disable billing
        r_below = client.post(
            "/internal/billing-killswitch",
            headers={"X-Internal-Sync-Token": "test-billing-token"},
            json=_envelope(0.50, 1.00),
        )
        assert r_below.status_code == 200
        assert r_below.json()["action"] == "none"
        mock_disable.assert_not_called()

        # 3. At/above threshold ($1.02 >= $1.00) -> unlinks billing!
        r_over = client.post(
            "/internal/billing-killswitch",
            headers={"X-Internal-Sync-Token": "test-billing-token"},
            json=_envelope(1.02, 1.00),
        )
        assert r_over.status_code == 200
        assert r_over.json()["status"] == "billing_disabled"
        mock_disable.assert_called_once_with("storm-desk-261218")
