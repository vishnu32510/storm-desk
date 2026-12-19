# Agent Prompts Log

This file records prompts given to the AI coding agent during Storm Desk development, grouped by phase, along with human verification notes.

## Phase 1: Planning & Architecture
- **Prompt 1:** Shared interview context and `PLAN.md` (15-line plan), architecture (Python + Pydantic extraction with deterministic validator, FastAPI + SQLite FTS5 backend, React + Leaflet UI), and data-trap analysis from `storm_reports.csv`, and asked the agent to write the exact extraction prompt and Pydantic validator script first.
- **Human review / correction:** Verified `PLAN.md` is committed before implementation code and confirmed 23 `event_type` values, 14 `damaged` categories, and edge cases (`\ufffd` characters, `67kt` attached knot suffix, `EF-U` -> `null`, wildfire suppression cost vs property damage, and strict null-vs-zero rules for deaths/injuries).

## Phase 2: Data Exploration Notebook
- **Prompt 2:** "can you create a notebook as well here i can see the csv record here"
- **Human review / correction:** Added `explore_reports.ipynb` with `pandas` + `ipykernel` in dev dependencies to inspect raw `storm_reports.csv` records, search/filter by state or keyword, review edge-case traps, and audit `records.jsonl` side-by-side with highlighted verbatim quotes.

## Phase 3: Extraction Prompt Hardening
- **Prompt 3:** Questioned whether sending full CSV metadata in the extraction prompt is necessary vs. sending only `text`, and chose **Option A** (keep `id`, `county, state` as non-quotable context for multi-county tornado disambiguation, and `text`; drop `date`, `time`, `lat`, `lon`).
- **Human review / correction:** Stripped `date` and `time` from `extraction/prompts.py` and explicitly labeled the `county, state` line as non-quotable context so the model extracts strictly from `text` while handling multi-county rows (`SD-0158`, `SD-0214`) cleanly.

## Phase 4: SQLite + FTS5 & FastAPI Backend (Steps 5–6)
- **Prompt 4:** "create the .env and also start building the 5-6 — what ui to use streamlit for question which llm should we go with like langchain graph or google adk?"
- **Human review / correction:** Created gitignored `.env`, built `backend/db.py` (SQLite + FTS5 + normalized `report_damaged`, preserving blank coordinates as SQL `NULL`), `backend/planner.py` (direct Pydantic `QueryPlan` with free-tier LLM + deterministic zero-key heuristic fallback + refusal guardrails), `backend/qa_engine.py` (parameterized SQL analytics + verbatim quote citations), and `backend/app.py` (FastAPI routes + test suite).

## Phase 5: Model Selection & React + Leaflet Single-Page UI (Steps 7–8)
- **Prompt 5:** Reviewed a personal reference repo's batch-job structure, configured the Gemini API key (benchmarked available models), and asked to split extraction vs. Q&A models (`gemini-4-helium` for extraction, `gemini-3.1-flash-lite` for fast Q&A) without running full extraction yet, and build the React + Leaflet UI.
- **Human review / correction:** Split `GEMINI_EXTRACT_MODEL` and `GEMINI_QA_MODEL` in `.env`/`.env.example`, hardened Gemini 3/4 response parsing to skip `thought` parts, built React + Vite + Tailwind + `react-leaflet` UI (`AnswerCard`, `ReportsTable`, `StormMap` skipping null coords, `ReportDrawer` with verbatim quote highlights), `./start.sh`, and `README.md`.

## Phase 6: Q&A Engine Refactor (`backend/qa/`)
- **Prompt 6:** Reviewed `backend/qa_engine.py` (684 lines) and asked to analyze and refactor steps 1–4.
- **Human review / correction:** Split the monolithic engine into `backend/qa/` (`models.py` Pydantic `AskResponse` contract, `sql.py` unified `ReportQuery` moving all `COUNT`/`SUM`/`AVG`/`MIN`/`MAX` arithmetic into SQLite, `citations.py` rule-based quote selector, `operations.py` dispatch table + unified partial-coverage notice across both analytical and retrieval modes, and `engine.py`), shrinking `qa_engine.py` to a 20-line compatibility shim.

## Phase 7: Deterministic Unit-Conversion Verification
- **Prompt 7:** Questioned whether extraction-time unit conversions (`$500 thousand`, `$2.5 million`, `knots × 1.15`, hail size words) should rely on AI math, and asked to add deterministic Python verification for all 3 in `extraction/validator.py`.
- **Human review / correction:** Added deterministic parsers & exact-match checks in `extraction/validator.py` for `knots × 1.15` (and `mph`), dollar unit multipliers (`K`/`thousand`, `M`/`million`, `B`/`billion`, plus multi-figure sums like `SD-0056`), and the NOAA hail-size lookup table (`pea`..`DVD` + decimal/fractional inches), verified with unit tests and existing `records.jsonl`.

## Phase 8: Extraction Telemetry (`extraction_runs.jsonl` → SQLite → `/metrics`)
- **Prompt 8:** Asked for separate batch-timing & token telemetry inspired by a previous batch-pipeline reference repo (`prompt_sha256`, `response_id`, `thoughts_tokens`, `retry_details`, `rows_per_sec`), loaded from git-tracked `extraction_runs.jsonl` into SQLite on startup and exposed via `/api/metrics` + a dedicated `/metrics` UI page.
- **Human review / correction:** Kept `records.jsonl` untouched for auto-scoring, added `extraction_runs` & `extraction_batches` SQLite tables in `backend/db.py`, exposed `GET /api/metrics` and SPA `/metrics` in `backend/app.py`, and built `MetricsPage.tsx` (KPI cards, inline batch latency bars, token breakdown, and deterministic validator retry audit log).

## Phase 9: Full 300-Report Extraction, Step 4 Audit & 12-Query QA
- **Prompt 9:** Checked AI Studio free-tier quotas (500 RPD / 15 RPM on Flash-Lite tiers), removed hardcoded `"300"` strings, ran full 300-report extraction, audited all validator warnings/traps, and ran 12 underwriter QA queries.
- **Human review / correction:** Switched from overloaded `gemini-3.5-flash-lite` (HTTP 503) to `gemini-3.1-flash-lite` using built-in checkpoint resume (270 reports in 3m59s, 0.88s/report). Fixed `SD-0188` (`\ufffd` wind quote) and 8 soft-warning misses (`SD-0004`, `SD-0066`, `SD-0091`, `SD-0131`, `SD-0167`, `SD-0183`, `SD-0220`, `SD-0238`) for 300/300 valid records; tightened `PLANNER_SYSTEM_PROMPT` so `"which state had the most X"` routes to `breakdown` + `group_by="state"`.

## Phase 10: Live Browser QA Polish & Domain Refinements
- **Prompt 10:** Tested live queries in the browser (`"one that has highest damage?"`, `"What are the all hail reported?"`, `"How many hail storms were reported?"`) and asked to return only the winning row(s) on `max`/`min`, include mixed-hazard hail reports (`hail_size_in IS NOT NULL`, 25 total including `SD-0269`), update the planner prompt accordingly, and add a category breakdown explorer to `explore_reports.ipynb`.
- **Human review / correction:** Updated `_op_extreme` to return only winning/tied reports, preserved backend rank order in `ReportsTable.tsx`, collapsed >6 source chips behind a toggle in `AnswerCard.tsx`, fixed scope phrasing (`"classified as Hail"`), matched hail queries against `event_type = 'Hail' OR hail_size_in IS NOT NULL` (citing `hail_size_in_quote`), updated `PLANNER_SYSTEM_PROMPT`, and added Section 6 category explorer to `explore_reports.ipynb`.

## Phase 11 — Google ADK Multi-Turn SQL Chat, ChatGPT/Gemini UI & Edge-Case Hardening
- **Prompt:** Add a multi-turn Google ADK SQL + FTS5 chat agent alongside Fast Planner using canonical Google ADK package layout (`adk_app/storm_desk_agent/`), build a ChatGPT/Gemini-style conversational workspace with synchronized Map + Table Evidence Panel, add `event_type IS NULL` filtering, enforce SQL NULL-safe negation (`IS NOT` + transparent `NULL` breakdown) and tie-safe `MAX`/`MIN`, and standardize fixed-order field display across the Report Inspector Drawer, Table, and Map popups.
- **Human review / correction:** Caught and fixed SQLite FTS5 `PRAGMA data_version` authorization inside the read-only sandbox, fixed circular import when running standalone `adk web adk_app --port 8001`, added transparent `NULL` split disclosure (`273` other named + `2` `NULL` = `275` non-hail), enforced `WHERE col = (SELECT MAX(col) ...)` over `LIMIT 1` so all 4 tied deadliest storms return even on singular queries, fixed `"a.m."` sentence splitting in `extract_verbatim_snippet`, and verified all 24 pytest cases and live multi-turn queries.

## Phase 12 — Repo Organization, Scalability ($O(N)$ Streaming & $O(\Delta)$ Upserts) & Multi-Provider Engines
- **Prompt:** Reorganize data into `data/{source,out,metrics,db}`, docs into `docs/`, and scripts into `scripts/`; accept any `*.csv` file(s) inside `data/source/` without renaming; fix extraction checkpointing from $O(N^2/b)$ to $O(N)$ streaming batches + append-only checkpoints and SQLite ingestion to incremental $O(\Delta)$ upserts with a `LOWER(state)` expression index; run `Single Query` via a pure native direct HTTP tool-calling loop (no ADK overhead); add live Provider & Model dropdowns supporting Gemini free-tier models, Groq (auto-discovered via `/openai/v1/models`), and local Ollama auto-ping; log outbound provider/model/endpoint/latency on every call.
- **Human review / correction:** Verified `EXPLAIN QUERY PLAN` switched `LOWER(state)` from full `SCAN` to `SEARCH USING INDEX idx_reports_state_lower`; caught & fixed FTS5 multi-word phrase rigidity by relaxing zero-hit phrases into token-AND groups; queried live Groq models (`openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`) and added HTTP `429` `Retry-After` backoff plus cross-provider `tool_call_id` alignment for mid-chat Gemini↔Groq switching; expanded test suite to 28 passing pytest cases.

## Phase 13 — Google Cloud Run CI/CD Pipeline & Custom Domain
- **Prompt:** Provision a dedicated GCP project (`storm-desk-261218`) and Artifact Registry repository (`us-central1`), create a multi-stage `Dockerfile` + `.dockerignore` pre-building `data/db/storm_desk.db` for fast cold starts, add a GitHub Actions workflow deploying both `storm-desk-web` (Cloud Run Service) and `storm-desk-extract` (Cloud Run Job) from one image with Secret Manager keys and an Artifact Registry `keepCount: 2` cleanup policy, and map `stormdesk.vishnupriyan.dev`.
- **Human review / correction:** Caught and resolved `artifactregistry.tags.delete` permission on subsequent `:latest` tag updates by upgrading the deployer SA from `artifactregistry.writer` to `artifactregistry.repoAdmin`, verified live `/api/health`, `/api/models`, and ADK Q&A on Cloud Run, and kept all secrets strictly out of git.
