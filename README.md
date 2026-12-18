# Storm Desk

Source-grounded underwriting Q&A over 300 real NOAA US storm reports, built using free tools only.

## Start the App in One Command

```bash
./start.sh
```

Then open **http://localhost:8000** in your browser.

- Works out of the box with **zero API keys** (falls back cleanly to our deterministic query planner).
- Optional: copy `.env.example` to `.env` and add a free-tier `GEMINI_API_KEY` (or `GROQ_API_KEY` / local Ollama) to enable LLM-assisted natural-language query planning (`GEMINI_QA_MODEL=gemini-3.1-flash-lite`) and extraction (`GEMINI_EXTRACT_MODEL=gemini-4-helium`).

## Architecture

1. **Extraction & Deterministic Verification (`extraction/`)**
   - Batched free-tier LLM extraction ([extraction/extract.py](extraction/extract.py)) converts each report in `storm_reports.csv` into a strict Pydantic v2 `StormRecord` ([extraction/schema.py](extraction/schema.py)) written to `records.jsonl`.
   - Every non-null `quote` is verified deterministically against the raw `text` (`quote in raw_text`) without stripping encoding characters (`\ufffd`), enforcing strict `null`-vs-`0` deaths/injuries, `EF0`–`EF5` (`EF-U` → `null`), `knots × 1.15` conversion, and `<= 30`-word summaries ([extraction/validator.py](extraction/validator.py)). Failed rows automatically retry up to 2 times with exact validation errors fed back to the model.
2. **Answer API (`backend/`)**
   - At startup, [backend/db.py](backend/db.py) joins `storm_reports.csv` + `records.jsonl` into local SQLite (`storm_desk.db`) with normalized `report_damaged` and an **FTS5** full-text index. Blank coordinates stay SQL `NULL` (never `0, 0`).
   - [backend/planner.py](backend/planner.py) maps plain-English questions into a typed Pydantic `QueryPlan` (`analytical` / `retrieval` / `unanswerable`) — never generating raw SQL or performing arithmetic.
   - [backend/qa_engine.py](backend/qa_engine.py) executes parameterized SQL aggregations (`COUNT`, `SUM`, `MAX`, `MIN`, `AVG`, `GROUP BY`) and FTS5 search, returning exact report IDs, verbatim quotes, or explicit `"Not in the data"` refusals.
3. **Single-Page Web UI (`frontend/`)**
   - React + Vite + Tailwind + `react-leaflet` (OpenStreetMap tiles), served directly by FastAPI on port `8000`.
   - Features a plain-English question box with 4 clickable sample queries, sourced answer card with clickable verbatim quote chips, sortable matching-reports table, interactive map (skipping pins for reports with blank coordinates and displaying exact mapped/unmapped counts), and a slide-over report inspector with highlighted verbatim quotes.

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
