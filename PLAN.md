# Storm Desk Implementation Plan (4 Hours)

1. Profile storm_reports.csv and set up repo skeleton (15 min) - Human
2. Define Pydantic schema, extraction prompt, and strict quote validator (30 min) - Human + AI Agent
3. Run batched free-tier LLM extraction across all 300 reports into records.jsonl (45 min) - Script + AI Agent
4. Fix validation failures, audit tricky rows (knots, EF-U, damage units), and re-run misses (30 min) - Human
5. Ingest records.jsonl and raw reports into SQLite with FTS5 full-text index (20 min) - AI Agent
6. Build FastAPI backend: intent router, deterministic SQL analytics, text search, and refusal guardrails (40 min) - AI Agent
7. Build React + Leaflet UI: question input, sourced answer card, expandable quotes, table, and map (40 min) - AI Agent
8. Verify with 10+ underwriter queries, add one-command start script, and write README (15 min) - Human + AI Agent
9. Record 3-minute demo video and verify deliverables (15 min) - Human

Agent delegation strategy:
- Delegate repo scaffolding, Pydantic models, SQLite/FTS5 setup, FastAPI routes, and React/Leaflet components to the AI agent.
- Keep human control over extraction edge cases, deterministic quote checks, SQL query verification, and final QA.
