"""Batched free-tier LLM extraction pipeline for Storm Desk.

Supports:
- Gemini API free tier (`LLM_PROVIDER=gemini`, requires `GEMINI_API_KEY`)
- Groq free tier (`LLM_PROVIDER=groq`, requires `GROQ_API_KEY`)
- Local Ollama (`LLM_PROVIDER=ollama`, offline via `OLLAMA_BASE_URL`)

Features:
- Small configurable batch size (default 5 reports per request)
- Exponential backoff on HTTP 429 / 5xx rate limits
- Deterministic Pydantic + verbatim quote validation on every record
- Up to 2 automatic per-row retries with exact validation errors fed back to the model
- Safe checkpointing/resume so reruns only process missing or failed report IDs
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

from backend.slack import notify_extraction_complete
from extraction.prompts import (
    SYSTEM_PROMPT,
    build_batch_user_prompt,
    build_retry_user_prompt,
)
from extraction.schema import StormRecord
from extraction.validator import load_reports_csv, resolve_csv_files, resolve_jsonl_files, validate_record


def _redact_secrets(msg: str) -> str:
    """Strip any API keys from exception/URL strings before logging."""
    return re.sub(r"([?&]key=)[^&\s'\"]+", r"\1REDACTED", msg)
def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _parse_json_response(raw: str, expect_records: bool = True) -> dict[str, Any]:
    cleaned = _strip_json_fences(raw)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            parsed = json.loads(cleaned[start : end + 1])
        else:
            raise
    if not expect_records:
        if not isinstance(parsed, dict):
            raise ValueError(f"Expected JSON object, got {type(parsed).__name__}")
        return parsed
    if isinstance(parsed, list):
        return {"records": parsed}
    if isinstance(parsed, dict) and "records" not in parsed and "id" in parsed:
        return {"records": [parsed]}
    if not isinstance(parsed, dict) or not isinstance(parsed.get("records"), list):
        raise ValueError(f"Expected JSON object with 'records' list, got keys: {list(parsed) if isinstance(parsed, dict) else type(parsed)}")
    return parsed


class LLMClient:
    """Minimal dependency-free HTTP client for Gemini free tier, Groq free tier, or local Ollama."""

    def __init__(self, provider: str, model: str | None = None, timeout: float = 120.0) -> None:
        self.provider = provider.lower().strip()
        self.timeout = timeout
        self.client = httpx.Client(timeout=timeout)
        self.last_usage: dict[str, int] = {}
        self.last_response_id: str = ""

        if self.provider == "gemini":
            self.api_key = os.getenv("GEMINI_API_KEY", "").strip()
            if not self.api_key:
                raise RuntimeError("GEMINI_API_KEY is not set. Add it to .env (never commit .env).")
            self.model = (
                model
                or os.getenv("GEMINI_EXTRACT_MODEL", "").strip()
                or os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
            )
        elif self.provider == "groq":
            self.api_key = os.getenv("GROQ_API_KEY", "").strip()
            if not self.api_key:
                raise RuntimeError("GROQ_API_KEY is not set. Add it to .env (never commit .env).")
            self.model = model or os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip()
        elif self.provider == "ollama":
            self.base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
            self.model = model or os.getenv("OLLAMA_MODEL", "qwen2.5:14b").strip()
        else:
            raise ValueError(f"Unsupported LLM_PROVIDER: {self.provider!r}. Use gemini, groq, or ollama.")

    def close(self) -> None:
        self.client.close()

    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        max_http_retries: int = 5,
        expect_records: bool = True,
    ) -> dict[str, Any]:
        """Call the configured provider with exponential backoff on 429/5xx and return parsed JSON."""
        backoff = 4.0
        last_err: Exception | None = None

        for attempt in range(1, max_http_retries + 1):
            try:
                raw_text = self._dispatch(system_prompt, user_prompt)
                return _parse_json_response(raw_text, expect_records=expect_records)
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                last_err = exc
                if status in (429, 500, 502, 503, 504) and attempt < max_http_retries:
                    retry_after = exc.response.headers.get("Retry-After")
                    wait_s = float(retry_after) if retry_after and retry_after.isdigit() else backoff
                    print(
                        f"  [HTTP {status}] Rate limited / transient error (attempt {attempt}/{max_http_retries}); "
                        f"sleeping {wait_s:.1f}s...",
                        file=sys.stderr,
                    )
                    time.sleep(wait_s)
                    backoff = min(backoff * 2.0, 60.0)
                    continue
                raise
            except (httpx.RequestError, json.JSONDecodeError, ValueError) as exc:
                last_err = exc
                if attempt < max_http_retries:
                    print(
                        f"  [Transient error: {exc}] Retrying ({attempt}/{max_http_retries}) after {backoff:.1f}s...",
                        file=sys.stderr,
                    )
                    time.sleep(backoff)
                    backoff = min(backoff * 2.0, 30.0)
                    continue
                raise

        raise RuntimeError(f"LLM call failed after {max_http_retries} attempts: {last_err}")

    def _dispatch(self, system_prompt: str, user_prompt: str) -> str:
        if self.provider == "gemini":
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
            payload = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {
                    "temperature": 0.0,
                    "responseMimeType": "application/json",
                },
            }
            resp = self.client.post(
                url,
                headers={"x-goog-api-key": self.api_key},
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
            meta = data.get("usageMetadata") or {}
            self.last_response_id = str(data.get("responseId") or "")
            self.last_usage = {
                "prompt_tokens": int(meta.get("promptTokenCount") or 0),
                "completion_tokens": int(meta.get("candidatesTokenCount") or 0),
                "thoughts_tokens": int(meta.get("thoughtsTokenCount") or 0),
                "total_tokens": int(meta.get("totalTokenCount") or 0),
            }
            candidates = data.get("candidates") or []
            if not candidates:
                raise ValueError(f"Gemini returned no candidates: {data}")
            parts = candidates[0].get("content", {}).get("parts", [])
            return "".join(p.get("text", "") for p in parts if not p.get("thought"))

        if self.provider == "groq":
            url = "https://api.groq.com/openai/v1/chat/completions"
            payload = {
                "model": self.model,
                "temperature": 0.0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            resp = self.client.post(
                url,
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
            usage = data.get("usage") or {}
            self.last_response_id = str(data.get("id") or "")
            self.last_usage = {
                "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                "completion_tokens": int(usage.get("completion_tokens") or 0),
                "thoughts_tokens": 0,
                "total_tokens": int(usage.get("total_tokens") or 0),
            }
            return data["choices"][0]["message"]["content"]

        # Ollama
        url = f"{self.base_url}/api/chat"
        payload = {
            "model": self.model,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.0},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        resp = self.client.post(url, json=payload)
        resp.raise_for_status()
        data = resp.json()
        p_tok = int(data.get("prompt_eval_count") or 0)
        c_tok = int(data.get("eval_count") or 0)
        self.last_usage = {
            "prompt_tokens": p_tok,
            "completion_tokens": c_tok,
            "total_tokens": p_tok + c_tok,
        }
        return data["message"]["content"]


def _load_existing_ids(jsonl_path: Path) -> set[str]:
    """Stream one `.jsonl` file or all `*.jsonl` shards in a directory and collect extracted IDs."""
    ids: set[str] = set()
    for shard in resolve_jsonl_files(jsonl_path):
        with shard.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    raw = json.loads(line)
                except json.JSONDecodeError:
                    continue
                rid = raw.get("id")
                if isinstance(rid, str) and rid:
                    ids.add(rid)
    return ids


def _resolve_shard_target(target_path: Path, default_stem: str, run_id: str) -> tuple[Path, bool]:
    """Return `(write_path, is_shard_dir)` supporting both single JSONL files and shard directories."""
    if target_path.is_dir() or target_path.suffix.lower() != ".jsonl":
        target_path.mkdir(parents=True, exist_ok=True)
        safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", default_stem).strip("_") or "shard"
        return target_path / f"{safe_stem}_{run_id}.jsonl", True
    return target_path, False


def _notify_web_sync(sync_url: str | None, sync_token: str | None) -> bool:
    """Optionally trigger POST /internal/sync on the web service for zero-redeploy SQLite refresh."""
    url = (sync_url or "").strip()
    if not url:
        return False
    headers = {"Content-Type": "application/json"}
    if sync_token and sync_token.strip():
        headers["X-Internal-Sync-Token"] = sync_token.strip()
    try:
        resp = httpx.post(url, headers=headers, json={}, timeout=60.0)
        resp.raise_for_status()
        print(f"Triggered live SQLite sync at {url}: {resp.text[:240]}")
        return True
    except Exception as exc:
        print(f"Warning: live SQLite sync webhook failed ({url}): {_redact_secrets(str(exc))}", file=sys.stderr)
        return False


def _count_csv_targets(
    csv_path: Path,
    skip_ids: set[str],
    only_ids: set[str] | None,
    limit: int | None,
) -> tuple[int, int]:
    """Stream one or more CSV files to count `(total_csv_rows, pending_rows)` in O(1) RAM."""
    total_rows = 0
    pending = 0
    for file_path in resolve_csv_files(csv_path):
        with file_path.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                total_rows += 1
                rid = row["id"]
                if only_ids is not None:
                    if rid in only_ids:
                        pending += 1
                elif rid not in skip_ids:
                    pending += 1
    if limit is not None:
        pending = min(pending, limit)
    return total_rows, pending


def _iter_csv_batches(
    csv_path: Path,
    skip_ids: set[str],
    batch_size: int,
    only_ids: set[str] | None = None,
    limit: int | None = None,
) -> Iterator[list[dict[str, str]]]:
    """Lazily stream rows across one CSV or all `*.csv` in a directory into O(batch_size) batches."""
    batch: list[dict[str, str]] = []
    yielded = 0
    for file_path in resolve_csv_files(csv_path):
        with file_path.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                rid = row["id"]
                if only_ids is not None:
                    if rid not in only_ids:
                        continue
                elif rid in skip_ids:
                    continue
                batch.append(row)
                yielded += 1
                if len(batch) >= batch_size:
                    yield batch
                    batch = []
                if limit is not None and yielded >= limit:
                    if batch:
                        yield batch
                    return
    if batch:
        yield batch


def _compact_jsonl_dedup(jsonl_path: Path) -> int:
    """Single-pass atomic deduplication (last-seen ID wins) used when --ids re-extracts existing rows."""
    if not jsonl_path.exists():
        return 0
    latest_lines: dict[str, str] = {}
    with jsonl_path.open("r", encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                rid = json.loads(stripped).get("id")
            except json.JSONDecodeError:
                continue
            if isinstance(rid, str) and rid:
                latest_lines[rid] = stripped
    tmp_path = jsonl_path.with_suffix(".jsonl.tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        for rid in sorted(latest_lines):
            f.write(latest_lines[rid] + "\n")
    tmp_path.replace(jsonl_path)
    return len(latest_lines)


def _load_existing_valid_records(jsonl_path: Path, reports: dict[str, dict[str, str]]) -> dict[str, StormRecord]:
    """Load already-valid records from records.jsonl so runs can resume cleanly."""
    existing: dict[str, StormRecord] = {}
    if not jsonl_path.exists():
        return existing
    with jsonl_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                continue
            rid = raw.get("id")
            if rid in reports:
                res = validate_record(raw, raw_text=reports[rid]["text"], expected_id=rid)
                if res.valid and res.record is not None:
                    existing[rid] = res.record
    return existing


def _append_records(jsonl_path: Path, records: list[StormRecord]) -> None:
    """Append newly validated records in O(b) time for crash-safe incremental checkpointing."""
    if not records:
        return
    jsonl_path.parent.mkdir(parents=True, exist_ok=True)
    with jsonl_path.open("a", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec.model_dump(mode="json"), ensure_ascii=False) + "\n")


def _write_records_sorted(
    jsonl_path: Path,
    records_by_id: dict[str, StormRecord],
    ordered_ids: list[str],
) -> None:
    """Atomically compact and sort records.jsonl in canonical CSV report ID order."""
    jsonl_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = jsonl_path.with_suffix(".jsonl.tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        for rid in ordered_ids:
            rec = records_by_id.get(rid)
            if rec is not None:
                f.write(json.dumps(rec.model_dump(mode="json"), ensure_ascii=False) + "\n")
    tmp_path.replace(jsonl_path)


def _append_metrics_log(metrics_path: Path | None, entry: dict[str, Any]) -> None:
    """Append one structured telemetry JSON line (kept separate from records.jsonl)."""
    if metrics_path is None:
        return
    metrics_path.parent.mkdir(parents=True, exist_ok=True)
    with metrics_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _add_usage(acc: dict[str, int], delta: dict[str, int]) -> None:
    for k in ("prompt_tokens", "completion_tokens", "thoughts_tokens", "total_tokens"):
        acc[k] = acc.get(k, 0) + int(delta.get(k, 0))


def extract_all(
    csv_path: Path,
    out_path: Path,
    provider: str,
    model: str | None = None,
    batch_size: int = 5,
    max_validation_retries: int = 2,
    delay_seconds: float = 1.0,
    only_ids: list[str] | None = None,
    limit: int | None = None,
    metrics_path: Path | None = Path("data/metrics/extraction_runs.jsonl"),
) -> tuple[int, list[str]]:
    """Run streaming batched extraction + strict validation + error-feedback retry over a CSV."""
    existing_ids = _load_existing_ids(out_path)
    only_id_set = set(only_ids) if only_ids else None
    total_csv_rows, pending_count = _count_csv_targets(csv_path, existing_ids, only_id_set, limit)

    llm = LLMClient(provider=provider, model=model)
    print(
        f"Streaming {total_csv_rows} CSV reports | Already in JSONL: {len(existing_ids)} | "
        f"To process: {pending_count} | Provider: {provider} | Model: {llm.model}"
    )
    if pending_count == 0:
        llm.close()
        print("Nothing to extract — all target reports already have valid records.")
        return len(existing_ids), []

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    prompt_sha256 = hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()[:12]
    shard_stem = csv_path.stem if csv_path.is_file() else "records"
    write_out_path, is_shard_out = _resolve_shard_target(out_path, shard_stem, run_id)
    write_metrics_path: Path | None = None
    if metrics_path is not None:
        write_metrics_path, _ = _resolve_shard_target(metrics_path, "run", run_id)
    run_start = time.perf_counter()
    total_batches = (pending_count + batch_size - 1) // batch_size
    failed_ids: list[str] = []
    failed_errors: dict[str, list[str]] = {}
    total_retries = 0
    processed_count = 0
    batch_durations: list[float] = []
    run_usage: dict[str, int] = {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "thoughts_tokens": 0,
        "total_tokens": 0,
    }

    any_written = False
    try:
        for batch_index, chunk_rows in enumerate(
            _iter_csv_batches(csv_path, existing_ids, batch_size, only_id_set, limit),
            start=1,
        ):
            chunk_ids = [r["id"] for r in chunk_rows]
            chunk_by_id = {r["id"]: r for r in chunk_rows}
            processed_count += len(chunk_rows)
            print(
                f"\nBatch {batch_index}/{total_batches}: "
                f"{chunk_ids[0]}..{chunk_ids[-1]} ({len(chunk_ids)} reports)"
            )

            batch_start = time.perf_counter()
            batch_usage: dict[str, int] = {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "thoughts_tokens": 0,
                "total_tokens": 0,
            }
            batch_retries = 0
            batch_valid = 0
            batch_new_records: list[StormRecord] = []
            batch_failed: list[str] = []
            batch_warnings = 0
            batch_retry_details: list[dict[str, Any]] = []
            batch_error_msg: str | None = None
            batch_response_id = ""

            llm_start = time.perf_counter()
            try:
                response = llm.complete_json(SYSTEM_PROMPT, build_batch_user_prompt(chunk_rows))
                _add_usage(batch_usage, llm.last_usage)
                batch_response_id = llm.last_response_id
                raw_by_id = {
                    str(item.get("id")): item
                    for item in response.get("records", [])
                    if isinstance(item, dict)
                }
            except Exception as exc:
                batch_error_msg = _redact_secrets(str(exc))
                print(f"  Batch request error: {batch_error_msg}", file=sys.stderr)
                raw_by_id = {}
            llm_duration_s = round(time.perf_counter() - llm_start, 3)

            for rid in chunk_ids:
                row = chunk_by_id[rid]
                candidate = raw_by_id.get(rid)
                if candidate is None:
                    errors = [f"Report {rid} was missing from batch output."]
                    result_valid = False
                    last_candidate: dict[str, Any] | str = "(missing from response)"
                else:
                    res = validate_record(candidate, raw_text=row["text"], expected_id=rid)
                    result_valid = res.valid
                    errors = res.errors
                    last_candidate = candidate
                    if res.valid and res.record is not None:
                        existing_ids.add(rid)
                        batch_new_records.append(res.record)
                        batch_valid += 1
                        batch_warnings += len(res.warnings)
                        warn_tag = f" ({len(res.warnings)} audit warnings)" if res.warnings else ""
                        print(f"  [OK] {rid}{warn_tag}")

                # Deterministic error-feedback retries (up to max_validation_retries)
                attempt = 0
                while not result_valid and attempt < max_validation_retries:
                    attempt += 1
                    batch_retries += 1
                    total_retries += 1
                    trigger_errors = list(errors)
                    print(f"  [RETRY {attempt}/{max_validation_retries}] {rid}: {errors[0]}")
                    if delay_seconds > 0:
                        time.sleep(delay_seconds)
                    try:
                        retry_resp = llm.complete_json(
                            SYSTEM_PROMPT,
                            build_retry_user_prompt(row, last_candidate, errors),
                        )
                        _add_usage(batch_usage, llm.last_usage)
                        retry_items = retry_resp.get("records") or []
                        retry_cand = retry_items[0] if retry_items else None
                    except Exception as exc:
                        safe_err = _redact_secrets(str(exc))
                        errors = [f"Retry request failed: {safe_err}"]
                        batch_retry_details.append(
                            {
                                "report_id": rid,
                                "attempt": attempt,
                                "trigger_errors": trigger_errors,
                                "resolved": False,
                                "error": safe_err,
                            }
                        )
                        continue

                    if not isinstance(retry_cand, dict):
                        errors = [f"Retry response did not contain a valid record object for {rid}."]
                        batch_retry_details.append(
                            {
                                "report_id": rid,
                                "attempt": attempt,
                                "trigger_errors": trigger_errors,
                                "resolved": False,
                            }
                        )
                        continue

                    res = validate_record(retry_cand, raw_text=row["text"], expected_id=rid)
                    last_candidate = retry_cand
                    if res.valid and res.record is not None:
                        existing_ids.add(rid)
                        batch_new_records.append(res.record)
                        result_valid = True
                        batch_valid += 1
                        batch_warnings += len(res.warnings)
                        warn_tag = f" ({len(res.warnings)} audit warnings)" if res.warnings else ""
                        print(f"  [FIXED] {rid} on retry {attempt}{warn_tag}")
                        batch_retry_details.append(
                            {
                                "report_id": rid,
                                "attempt": attempt,
                                "trigger_errors": trigger_errors,
                                "resolved": True,
                            }
                        )
                    else:
                        errors = res.errors
                        batch_retry_details.append(
                            {
                                "report_id": rid,
                                "attempt": attempt,
                                "trigger_errors": trigger_errors,
                                "resolved": False,
                            }
                        )

                if not result_valid:
                    failed_ids.append(rid)
                    batch_failed.append(rid)
                    failed_errors[rid] = list(errors)
                    print(f"  [FAILED] {rid}: {errors}", file=sys.stderr)

            # O(b) append-only checkpoint after every batch (avoids O(N^2/b) full rewrites)
            if batch_new_records:
                _append_records(write_out_path, batch_new_records)
                any_written = True

            total_batch_duration_s = round(time.perf_counter() - batch_start, 3)
            batch_durations.append(total_batch_duration_s)
            _add_usage(run_usage, batch_usage)

            _append_metrics_log(
                write_metrics_path,
                {
                    "type": "batch",
                    "run_id": run_id,
                    "batch_index": batch_index,
                    "total_batches": total_batches,
                    "provider": provider,
                    "model": llm.model,
                    "prompt_sha256": prompt_sha256,
                    "response_id": batch_response_id,
                    "report_ids": chunk_ids,
                    "batch_size": len(chunk_ids),
                    "llm_duration_s": llm_duration_s,
                    "total_batch_duration_s": total_batch_duration_s,
                    "rows_per_sec": round(len(chunk_ids) / max(total_batch_duration_s, 0.001), 3),
                    "retry_count": batch_retries,
                    "retry_details": batch_retry_details,
                    "valid_count": batch_valid,
                    "failed_ids": batch_failed,
                    "warning_count": batch_warnings,
                    "batch_error": batch_error_msg,
                    "usage": batch_usage,
                    "completed_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                },
            )
            print(
                f"  -> Batch {batch_index}/{total_batches} finished in {total_batch_duration_s:.2f}s "
                f"(LLM: {llm_duration_s:.2f}s | {batch_valid}/{len(chunk_ids)} valid | "
                f"{batch_retries} retries | {batch_usage['total_tokens']} tokens)"
            )

            if delay_seconds > 0 and batch_index < total_batches:
                time.sleep(delay_seconds)
    finally:
        # Compact/deduplicate only when --ids re-extracted existing rows into a single file
        if any_written and only_id_set is not None and not is_shard_out:
            _compact_jsonl_dedup(write_out_path)
        llm.close()

    total_duration_s = round(time.perf_counter() - run_start, 3)
    avg_batch_s = round(sum(batch_durations) / len(batch_durations), 3) if batch_durations else 0.0
    avg_per_report_s = round(total_duration_s / processed_count, 3) if processed_count else 0.0
    rows_per_sec = round(processed_count / max(total_duration_s, 0.001), 3) if processed_count else 0.0
    _append_metrics_log(
        write_metrics_path,
        {
            "type": "run_summary",
            "run_id": run_id,
            "provider": provider,
            "model": llm.model,
            "prompt_sha256": prompt_sha256,
            "processed_reports": processed_count,
            "total_valid_in_jsonl": len(existing_ids),
            "failed_ids": failed_ids,
            "failed_errors": failed_errors,
            "total_retries": total_retries,
            "total_duration_s": total_duration_s,
            "avg_batch_duration_s": avg_batch_s,
            "avg_seconds_per_report": avg_per_report_s,
            "rows_per_sec": rows_per_sec,
            "total_tokens": run_usage,
            "completed_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
    )

    print(
        f"\nDone in {total_duration_s:.2f}s ({avg_batch_s:.2f}s/batch, {avg_per_report_s:.2f}s/report) | "
        f"Valid saved: {len(existing_ids)}/{total_csv_rows} | Failed: {len(failed_ids)} | "
        f"Retries: {total_retries} | Tokens: {run_usage['total_tokens']:,}"
    )
    if write_metrics_path is not None:
        print(f"Batch timing & token telemetry appended to: {write_metrics_path}")
    if any_written:
        print(f"Validated JSONL records written to: {write_out_path}")
    if failed_ids:
        print(f"Failed IDs (re-run with --ids {' '.join(failed_ids)}): {failed_ids}", file=sys.stderr)
    return len(existing_ids), failed_ids


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Run batched free-tier LLM extraction for Storm Desk")
    parser.add_argument("--csv", type=Path, default=Path("data/source"))
    parser.add_argument("--out", type=Path, default=Path("data/out/records.jsonl"))
    parser.add_argument(
        "--metrics-log",
        type=Path,
        default=Path("data/metrics/extraction_runs.jsonl"),
        help="Separate JSONL telemetry log for batch timing, retries, and token usage",
    )
    parser.add_argument("--provider", default=os.getenv("LLM_PROVIDER", "gemini"), choices=["gemini", "groq", "ollama"])
    parser.add_argument("--model", default=None, help="Override default model for provider")
    parser.add_argument("--batch-size", type=int, default=10, help="Reports per LLM call (default 5)")
    parser.add_argument("--retries", type=int, default=2, help="Max validation retries per failed row (default 2)")
    parser.add_argument("--delay", type=float, default=1.5, help="Seconds to pause between calls (default 1.5)")
    parser.add_argument("--ids", nargs="*", default=None, help="Optional specific report IDs to (re-)extract")
    parser.add_argument("--limit", type=int, default=None, help="Optional cap on number of reports to process")
    args = parser.parse_args(argv)

    csv_target = args.csv
    target_obj = os.getenv("TARGET_CSV_OBJECT", "").strip()
    gcs_mount = os.getenv("GCS_MOUNT_PATH", "").strip()
    if target_obj and gcs_mount:
        candidate = (Path(gcs_mount) / target_obj.lstrip("/")).resolve()
        mount_root = Path(gcs_mount).resolve()
        if mount_root in candidate.parents and candidate.exists():
            print(f"Scoped extraction to Pub/Sub object: {candidate}")
            csv_target = candidate

    total_valid, failed = extract_all(
        csv_path=csv_target,
        out_path=args.out,
        provider=args.provider,
        model=args.model,
        batch_size=args.batch_size,
        max_validation_retries=args.retries,
        delay_seconds=args.delay,
        only_ids=args.ids,
        limit=args.limit,
        metrics_path=args.metrics_log,
    )
    synced = _notify_web_sync(
        os.getenv("STORM_SYNC_URL"),
        os.getenv("INTERNAL_SYNC_TOKEN"),
    )
    notify_extraction_complete(
        source=target_obj or str(csv_target),
        total_valid=total_valid,
        failed_ids=failed,
        synced=synced,
        provider=args.provider,
        model=args.model or os.getenv("GEMINI_EXTRACT_MODEL") or os.getenv("GEMINI_MODEL"),
    )
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
