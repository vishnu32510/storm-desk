"""Tests for GCS shard ingestion, /internal/sync, and /internal/pubsub-ingest."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import create_app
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
