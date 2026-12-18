# Storm Desk

Source-grounded underwriting intelligence over 300 real NOAA 2025 US storm reports, built using free tools only.

## Start the App in One Command

```bash
./start.sh
```

Then open **http://localhost:8000** in your browser (and **http://localhost:8000/metrics** for extraction pipeline telemetry).

- Works out of the box with **zero API keys** via **Fast Planner** (deterministic heuristic fallback).
- Copy `.env.example` to `.env` and add a free-tier `GEMINI_API_KEY` to enable **ADK Chat** (multi-turn Google ADK SQL + FTS5 conversational agent on `gemini-3.1-flash-lite`) and LLM-assisted query planning / extraction.
- Optional: launch Google's built-in **ADK Developer Web UI** on port `8001`:
  ```bash
  uv run adk web adk_app --port 8001
  ```

## Architecture

1. **Extraction & Deterministic Verification (`extraction/`)**
   - Batched free-tier LLM extraction ([extraction/extract.py](extraction/extract.py)) converts each report in `storm_reports.csv` into a strict Pydantic v2 `StormRecord` ([extraction/schema.py](extraction/schema.py)) written to `records.jsonl`.
   - Every non-null `quote` is verified deterministically against the raw `text` (`quote in raw_text`) without stripping encoding characters (`\ufffd`), enforcing strict `null`-vs-`0` deaths/injuries, `EF0`–`EF5` (`EF-U` → `null`), exact `knots × 1.15`, dollar unit multipliers (`$500 thousand`, `$2.5 million`), NOAA hail sizes (`golfball=1.75`, `DVD=4.75`), and `<= 30`-word summaries ([extraction/validator.py](extraction/validator.py)). Failed rows automatically retry up to 2 times with exact validation errors fed back to the model.
   - Batch timing, `prompt_sha256`, Gemini `response_id`, validator retry details, throughput (`rows/s`), and token usage (`prompt`, `completion`, `thoughts`, `total`) are logged separately in append-only `extraction_runs.jsonl` so `records.jsonl` stays strictly clean for auto-scoring.
2. **Dual Q&A Backend (`adk_app/` + `backend/`)**
   - At startup, [backend/db.py](backend/db.py) joins `storm_reports.csv`, `records.jsonl`, and `extraction_runs.jsonl` into local SQLite (`storm_desk.db`) with normalized `report_damaged`, an **FTS5** full-text index, and `extraction_runs` / `extraction_batches` telemetry tables. Blank coordinates stay SQL `NULL` (never `0, 0`).
   - **ADK Chat (`adk_app/storm_desk_agent/` + [backend/qa/adk_agent.py](backend/qa/adk_agent.py)):** Canonical Google ADK `LlmAgent` (`root_agent`) with `InMemorySessionService` for multi-turn follow-ups and 3 tools (`run_readonly_sql`, `search_reports_fts`, `select_citations`). Executes strictly inside a read-only SQLite sandbox (`?mode=ro` + C-level `set_authorizer` + VM-op limit) with NULL-safe SQL negation (`IS NOT` + transparent `NULL` split disclosure), tie-safe `MAX`/`MIN`, fast refusal guardrails, and deterministic Python quote/table/map grounding from SQLite.
   - **Fast Planner ([backend/planner.py](backend/planner.py) + [backend/qa/](backend/qa/)):** Single-turn typed Pydantic `QueryPlan` (`analytical` / `retrieval` / `unanswerable`) dispatched to parameterized SQLite/FTS5 handlers — zero raw SQL generation and works completely offline without an API key.
   - API endpoints: `POST /api/ask` (`engine: "adk" | "planner"`, `session_id`), `DELETE /api/sessions/{session_id}`, `GET /api/reports`, `GET /api/reports/{id}`, `GET /api/metrics`, `GET /api/health`.
3. **Single-Page Web UI (`frontend/`)**
   - React + Vite + Tailwind + `react-leaflet` (OpenStreetMap tiles), served directly by FastAPI on port `8000`.
   - **`/` (Underwriter Workspace):** Header switcher between **ADK Chat** (ChatGPT/Gemini-style multi-turn split workspace with clickable inline `SD-XXXX` badges, verbatim source chips, expandable `View SQL` tool trace, and synchronized `Split | Map | Table` Live Evidence Panel) and **Fast Planner** (classic single-turn search view). Includes a fixed-order 8-field **Report Inspector Drawer** with yellow-highlighted verbatim quotes and explicit `Not stated (null)` markers, plus a Leaflet map that strictly omits blank coordinates with exact mapped/unmapped counts.
   - **`/metrics` (Pipeline Telemetry View):** KPI cards, run summaries (`prompt_sha256`, `rows/s`), per-batch latency bars, token breakdown, and a deterministic validator retry audit log loaded from SQLite via `GET /api/metrics`.

## Extraction Results (All 300 Reports)

- **Coverage & validation:** **300 / 300** valid records in `records.jsonl` (`0` hard errors, `0` missing IDs, `0` duplicates; all 23 NOAA `event_type` values plus 2 `null` rows verified against `storm_reports.csv`).
- **Batch run performance (`extraction_runs.jsonl`, inspectable at `/metrics`):**
  - First 30 reports on `gemini-3.5-flash-lite` (encountered transient HTTP 503 overload), resumed cleanly via checkpointing for the remaining 270 reports on **`gemini-3.1-flash-lite`** (**27 batches of 10 in 3m59s — 5.46s/batch, 0.88s/report, 175,141 tokens**).
  - Deterministic Python validation caught & auto-repaired quote/zero-guard mistakes during extraction (`SD-0130`, `SD-0192`, `SD-0248`), flagged the `\ufffd` encoding trap on `SD-0188`, and surfaced 8 additional missed injury/death/damage/wind fields via soft audit warnings that were audited and verified in Step 4.

## Useful Commands

```bash
# Run extraction across all 300 reports (resumable, checkpoints every batch)
uv run python -m extraction.extract --provider gemini --batch-size 5

# Validate records.jsonl and print soft audit warnings for manual review
uv run python -m extraction.validator --show-warnings

# Run unit & integration tests (24 tests covering validator, SQL/FTS5, ADK read-only sandbox & API)
uv run pytest -v

# Launch Google ADK Developer Web UI (optional debug/trace view on port 8001)
uv run adk web adk_app --port 8001

# Rebuild frontend & start server
./start.sh --rebuild
```

## What I Would Do Next

1. Add hybrid semantic vector retrieval alongside SQLite FTS5 to catch narrative synonyms (e.g., "pickup truck washed off highway" matching "vehicles swept away") while keeping verbatim substring verification.
2. Add episode-level deduplication for multi-county tornado narratives (`SD-0158`, `SD-0214`) and wildfire suppression-cost classification flags so underwriters can toggle property-loss vs. emergency-response spend.
3. Persist ADK chat sessions and per-row extraction job state in SQLite/Postgres with automated golden-question regression evals (`adk eval`) in CI.
