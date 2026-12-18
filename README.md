# Storm Desk

Source-grounded underwriting Q&A over 300 real NOAA US storm reports, built using free tools only.

## Start the App in One Command

```bash
./start.sh
```

Then open **http://localhost:8000** in your browser (and **http://localhost:8000/metrics** for extraction pipeline telemetry).

- Works out of the box with **zero API keys** (falls back cleanly to our deterministic query planner).
- Optional: copy `.env.example` to `.env` and add a free-tier `GEMINI_API_KEY` (or `GROQ_API_KEY` / local Ollama) to enable LLM-assisted natural-language query planning (`GEMINI_QA_MODEL=gemini-3.1-flash-lite`) and extraction (`GEMINI_EXTRACT_MODEL=gemini-4-helium`).

## Architecture

1. **Extraction & Deterministic Verification (`extraction/`)**
   - Batched free-tier LLM extraction ([extraction/extract.py](extraction/extract.py)) converts each report in `storm_reports.csv` into a strict Pydantic v2 `StormRecord` ([extraction/schema.py](extraction/schema.py)) written to `records.jsonl`.
   - Every non-null `quote` is verified deterministically against the raw `text` (`quote in raw_text`) without stripping encoding characters (`\ufffd`), enforcing strict `null`-vs-`0` deaths/injuries, `EF0`–`EF5` (`EF-U` → `null`), exact `knots × 1.15`, dollar unit multipliers (`$500 thousand`, `$2.5 million`), NOAA hail sizes (`golfball=1.75`, `DVD=4.75`), and `<= 30`-word summaries ([extraction/validator.py](extraction/validator.py)). Failed rows automatically retry up to 2 times with exact validation errors fed back to the model.
   - Batch timing, `prompt_sha256`, Gemini `response_id`, validator retry details, throughput (`rows/s`), and token usage (`prompt`, `completion`, `thoughts`, `total`) are logged separately in append-only `extraction_runs.jsonl` so `records.jsonl` stays strictly clean for auto-scoring.
2. **Answer API & Telemetry (`backend/`)**
   - At startup, [backend/db.py](backend/db.py) joins `storm_reports.csv`, `records.jsonl`, and `extraction_runs.jsonl` into local SQLite (`storm_desk.db`) with normalized `report_damaged`, an **FTS5** full-text index, and `extraction_runs` / `extraction_batches` telemetry tables. Blank coordinates stay SQL `NULL` (never `0, 0`).
   - [backend/planner.py](backend/planner.py) maps plain-English questions into a typed Pydantic `QueryPlan` (`analytical` / `retrieval` / `unanswerable`) — never generating raw SQL or performing arithmetic.
   - [backend/qa/](backend/qa/) executes parameterized SQL aggregations (`COUNT`, `SUM`, `MAX`, `MIN`, `AVG`, `GROUP BY`) and FTS5 search, returning exact report IDs, verbatim quotes, or explicit `"Not in the data"` refusals.
   - `GET /api/metrics` exposes SQL-aggregated extraction latency, retry counts, and token usage.
3. **Single-Page Web UI (`frontend/`)**
   - React + Vite + Tailwind + `react-leaflet` (OpenStreetMap tiles), served directly by FastAPI on port `8000`.
   - **`/` (Underwriter Workspace):** Plain-English question box with 4 clickable sample queries, sourced answer card with clickable verbatim quote chips, sortable matching-reports table, interactive map (skipping pins for reports with blank coordinates and displaying exact mapped/unmapped counts), and a slide-over report inspector with highlighted verbatim quotes.
   - **`/metrics` (Pipeline Telemetry View):** KPI cards, run summaries (`prompt_sha256`, `rows/s`), per-batch latency bars, token breakdown, and a deterministic validator retry audit log loaded from SQLite via `GET /api/metrics`.

## Extraction Results (All 300 Reports)

- **Coverage & validation:** **300 / 300** valid records in `records.jsonl` (`0` hard errors, `0` missing IDs, `0` duplicates; every non-null quote verified verbatim against `storm_reports.csv`).
- **Batch run performance (`extraction_runs.jsonl`, inspectable at `/metrics`):**
  - First 30 reports on `gemini-3.5-flash-lite` (encountered transient HTTP 503 overload), resumed cleanly via checkpointing for the remaining 270 reports on **`gemini-3.1-flash-lite`** (**27 batches of 10 in 3m59s — 5.46s/batch, 0.88s/report, 175,141 tokens**).
  - Deterministic Python validation caught & auto-repaired quote/zero-guard mistakes during extraction (`SD-0130`, `SD-0192`, `SD-0248`), flagged the `\ufffd` encoding trap on `SD-0188`, and surfaced 8 additional missed injury/death/damage/wind fields via soft audit warnings that were audited and verified in Step 4.

## Useful Commands

```bash
# Run extraction across all 300 reports (resumable, checkpoints every batch)
uv run python -m extraction.extract --provider gemini --batch-size 5

# Validate records.jsonl and print soft audit warnings for manual review
uv run python -m extraction.validator --show-warnings

# Run unit & integration tests
uv run pytest -v

# Rebuild frontend & start server
./start.sh --rebuild
```

## What I Would Do Next

1. Add native Gemini function-calling + multi-turn follow-up context so underwriters can refine filters conversationally (e.g., "now filter those to over $1M").
2. Add semantic vector retrieval alongside SQLite FTS5 to catch phrasing synonyms (e.g., "auto" matching "vehicle", "mobile dwelling" matching "trailer") while keeping verbatim substring verification.
3. Replace local JSONL checkpointing with a per-row SQLite/Postgres job-state table + dead-letter audit view and add county-level deduplication for multi-county tornado narratives (`SD-0158`, `SD-0214`).
