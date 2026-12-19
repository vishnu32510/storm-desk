# Storm Desk

Source-grounded underwriting intelligence over NOAA 2025 US storm reports, built using free tools only.

- **Live Demo (Google Cloud Run):** https://storm-desk-web-5vta4wvhnq-uc.a.run.app *(custom domain: https://stormdesk.vishnupriyan.dev)*
- **Pipeline Telemetry:** https://storm-desk-web-5vta4wvhnq-uc.a.run.app/metrics

## Start the App in One Command

```bash
./scripts/start.sh
```

Then open **http://localhost:8000** in your browser (and **http://localhost:8000/metrics** for extraction pipeline telemetry).

- Project plan & AI workflow log: [docs/PLAN.md](docs/PLAN.md) · [docs/AGENT_PROMPTS.md](docs/AGENT_PROMPTS.md)

- Works out of the box with **zero API keys** (falls back cleanly to an offline deterministic heuristic planner).
- Copy `.env.example` to `.env` and add a free-tier `GEMINI_API_KEY` to enable Google ADK SQL + FTS5 tool calling (`gemini-3.1-flash-lite`) in both **ADK Chat** (multi-turn session memory) and **Single Query** (stateless one-shot).
- Optional: launch Google's built-in **ADK Developer Web UI** on port `8001`:
  ```bash
  uv run adk web adk_app --port 8001
  ```

## Data Layout (`data/`)

```text
data/
├── source/storm_reports.csv       # Raw NOAA input CSV (override via STORM_CSV_PATH)
├── out/records.jsonl              # Validated extracted JSONL (override via STORM_JSONL_PATH)
├── metrics/extraction_runs.jsonl  # Append-only batch timing & token telemetry (STORM_METRICS_PATH)
└── db/storm_desk.db               # Local SQLite + FTS5 DB (gitignored, auto-synced on startup)
```

## Architecture

1. **Extraction & Deterministic Verification (`extraction/`)**
   - Batched free-tier LLM extraction ([extraction/extract.py](extraction/extract.py)) converts each report in `data/source/storm_reports.csv` into a strict Pydantic v2 `StormRecord` ([extraction/schema.py](extraction/schema.py)) written to `data/out/records.jsonl`.
   - Every non-null `quote` is verified deterministically against the raw `text` (`quote in raw_text`) without stripping encoding characters (`\ufffd`), enforcing strict `null`-vs-`0` deaths/injuries, `EF0`–`EF5` (`EF-U` → `null`), exact `knots × 1.15`, dollar unit multipliers (`$500 thousand`, `$2.5 million`), NOAA hail sizes (`golfball=1.75`, `DVD=4.75`), and `<= 30`-word summaries ([extraction/validator.py](extraction/validator.py)). Failed rows automatically retry up to 2 times with exact validation errors fed back to the model.
   - **Linear `O(N)` resumable checkpointing:** Each batch appends newly validated records in `O(b)` time and performs a single atomic sort/compaction pass at run end. Batch timing, `prompt_sha256`, Gemini `response_id`, validator retry details, throughput (`rows/s`), and token usage are logged separately in append-only `data/metrics/extraction_runs.jsonl`.
2. **Unified Google ADK Backend (`adk_app/` + `backend/`)**
   - At startup, [backend/db.py](backend/db.py) performs **incremental `O(Δ)` SQLite + FTS5 upsert sync** using per-row SHA-256 hashes (joining `data/source/storm_reports.csv`, `data/out/records.jsonl`, and `data/metrics/extraction_runs.jsonl` into `data/db/storm_desk.db`). Blank coordinates stay SQL `NULL` (never `0, 0`).
   - **Dual Q&A Engines sharing 3 read-only SQLite + FTS5 tools** (`run_readonly_sql`, `search_reports_fts`, `select_citations` inside a `?mode=ro` + C-level `set_authorizer` sandbox, with NULL-safe SQL negation, tie-safe `MAX`/`MIN`, fast refusal guardrails, and deterministic Python quote/table/map grounding):
     - **`ADK Chat` (`engine="adk"`, `adk_app/storm_desk_agent/` + [backend/qa/adk_agent.py](backend/qa/adk_agent.py)):** Canonical Google ADK `LlmAgent` (`root_agent`) with `InMemorySessionService` for persistent multi-turn session memory.
     - **`Single Query` (`engine="planner"`, [backend/qa/direct_agent.py](backend/qa/direct_agent.py)):** Lightweight **native direct HTTP tool-calling loop** (zero ADK framework overhead, no session memory) supporting Gemini (`:generateContent` + `functionDeclarations`), Groq, and local Ollama (`/v1/chat/completions`), with automatic offline heuristic fallback if no API key is set.
   - API endpoints: `POST /api/ask`, `DELETE /api/sessions/{session_id}`, `GET /api/models` (live provider/model discovery for Gemini, optional Groq, and local Ollama ping), `GET /api/reports`, `GET /api/reports/{id}`, `GET /api/metrics`, `GET /api/health`.
3. **Single-Page Web UI (`frontend/`)**
   - React + Vite + Tailwind + `react-leaflet` (OpenStreetMap tiles), served directly by FastAPI on port `8000`.
   - **`/` (Underwriter Workspace):** Header switcher between **ADK Chat** and **Single Query**, paired with dynamic **Provider & Model dropdowns** (all free-tier Gemini models defaulting to `.env`, plus Groq when `GROQ_API_KEY` is configured and local Ollama when reachable on `OLLAMA_BASE_URL`). Includes a ChatGPT/Gemini-style multi-turn split workspace with clickable inline `SD-XXXX` badges, verbatim source chips, expandable `View SQL` tool trace, synchronized `Split | Map | Table` Live Evidence Panel, and a fixed-order 8-field **Report Inspector Drawer** with yellow-highlighted verbatim quotes and explicit `Not stated (null)` markers.
   - **`/metrics` (Pipeline Telemetry View):** KPI cards, run summaries (`prompt_sha256`, `rows/s`), per-batch latency bars, token breakdown, and a deterministic validator retry audit log loaded from SQLite via `GET /api/metrics`.

## Extraction Results (All 300 Reports)

- **Coverage & validation:** **300 / 300** valid records in `data/out/records.jsonl` (`0` hard errors, `0` missing IDs, `0` duplicates; all 23 NOAA `event_type` values plus 2 `null` rows verified against `data/source/storm_reports.csv`).
- **Batch run performance (`data/metrics/extraction_runs.jsonl`, inspectable at `/metrics`):**
  - First 30 reports on `gemini-3.5-flash-lite` (encountered transient HTTP 503 overload), resumed cleanly via checkpointing for the remaining 270 reports on **`gemini-3.1-flash-lite`** (**27 batches of 10 in 3m59s — 5.46s/batch, 0.88s/report, 175,141 tokens**).
  - Deterministic Python validation caught & auto-repaired quote/zero-guard mistakes during extraction (`SD-0130`, `SD-0192`, `SD-0248`), flagged the `\ufffd` encoding trap on `SD-0188`, and surfaced 8 additional missed injury/death/damage/wind fields via soft audit warnings that were audited and verified in Step 4.

## Useful Commands

```bash
# Run extraction across all *.csv files in data/source/ (resumable, O(N) append-only batch checkpointing)
uv run python -m extraction.extract --csv data/source --out data/out/records.jsonl

# Validate records.jsonl and print soft audit warnings for manual review
uv run python -m extraction.validator --show-warnings

# Run unit & integration tests (25 tests covering validator, incremental DB sync, ADK read-only sandbox & API)
uv run pytest -v

# Launch Google ADK Developer Web UI (optional debug/trace view on port 8001)
uv run adk web adk_app --port 8001

# Rebuild frontend & start server
./scripts/start.sh --rebuild
```

## What I Would Do Next

1. Add hybrid semantic vector retrieval alongside SQLite FTS5 to catch narrative synonyms (e.g., "pickup truck washed off highway" matching "vehicles swept away") while keeping verbatim substring verification.
2. Add episode-level deduplication for multi-county tornado narratives (`SD-0158`, `SD-0214`) and wildfire suppression-cost classification flags so underwriters can toggle property-loss vs. emergency-response spend.
3. Persist ADK chat sessions and per-row extraction job state in SQLite/Postgres with automated golden-question regression evals (`adk eval`) in CI.
