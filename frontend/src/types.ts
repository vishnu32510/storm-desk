export interface DamagedItem {
  value: string;
  quote: string;
}

export interface StormReport {
  id: string;
  state: string;
  county: string;
  date: string;
  time: string;
  lat: number | null;
  lon: number | null;
  has_extracted: boolean;
  event_type: string | null;
  event_type_quote: string | null;
  deaths: number | null;
  deaths_quote: string | null;
  injuries: number | null;
  injuries_quote: string | null;
  property_damage_usd: number | null;
  property_damage_usd_quote: string | null;
  hail_size_in: number | null;
  hail_size_in_quote: string | null;
  wind_speed_mph: number | null;
  wind_speed_mph_quote: string | null;
  tornado_rating: string | null;
  tornado_rating_quote: string | null;
  damaged: DamagedItem[];
  summary: string | null;
  raw_text: string;
  matched_quotes: string[];
}

export interface SourceCitation {
  report_id: string;
  field: string;
  value: string | number | null;
  quote: string;
  state: string;
  county: string;
  date: string;
}

export interface MapStats {
  total_matching: number;
  mapped_count: number;
  unmapped_count: number;
}

export type QaEngine = "planner" | "adk";
export type LlmProviderId = "gemini" | "groq" | "ollama";

export interface ModelOption {
  id: string;
  label: string;
}

export interface ProviderCatalogEntry {
  id: LlmProviderId;
  label: string;
  default_model: string;
  base_url?: string;
  models: ModelOption[];
}

export interface ModelsCatalogResponse {
  default_provider: string;
  default_model: string;
  providers: ProviderCatalogEntry[];
}

export interface AdkToolCall {
  tool: string;
  sql?: string;
  terms?: string[];
  match_mode?: string;
  state?: string | null;
  fts_query?: string;
  ok?: boolean;
  row_count?: number;
  observed_ids_count?: number;
  report_ids_count?: number;
  cited_field?: string;
  not_in_data?: boolean;
  error?: string;
  duration_ms?: number;
}

export interface AskResponse {
  question: string;
  answer: string;
  mode: "analytical" | "retrieval" | "unanswerable";
  not_in_data: boolean;
  planner_used: string;
  session_id?: string | null;
  query_plan: Record<string, unknown> | null;
  sources: SourceCitation[];
  reports: StormReport[];
  map_stats: MapStats;
  stats: Record<string, unknown>;
}

export interface HealthResponse {
  status: string;
  llm_provider: string;
  qa_model: string;
  agent_model?: string;
  adk_available?: boolean;
  extract_model: string;
  total_reports: number;
  extracted_reports: number;
  mapped_reports: number;
  unmapped_reports: number;
  states_count: number;
  min_date: string | null;
  max_date: string | null;
}

export interface TokenUsage {
  prompt_tokens: number;
  completion_tokens: number;
  thoughts_tokens: number;
  total_tokens: number;
}

export interface RetryDetail {
  report_id: string;
  attempt: number;
  trigger_errors: string[];
  resolved: boolean;
  error?: string;
}

export interface ExtractionRunSummary {
  run_id: string;
  provider: string;
  model: string;
  prompt_sha256: string | null;
  processed_reports: number;
  total_valid_in_jsonl: number;
  failed_count: number;
  failed_ids: string[];
  total_retries: number;
  total_duration_s: number;
  avg_batch_duration_s: number;
  avg_seconds_per_report: number;
  rows_per_sec: number;
  usage: TokenUsage;
  completed_at_utc: string;
}

export interface ExtractionBatchLog {
  run_id: string;
  batch_index: number;
  total_batches: number;
  provider: string;
  model: string;
  prompt_sha256: string | null;
  response_id: string | null;
  report_ids: string[];
  batch_size: number;
  llm_duration_s: number;
  total_batch_duration_s: number;
  rows_per_sec: number;
  retry_count: number;
  retry_details: RetryDetail[];
  valid_count: number;
  failed_ids: string[];
  warning_count: number;
  batch_error: string | null;
  usage: TokenUsage;
  completed_at_utc: string;
}

export interface MetricsResponse {
  dataset: {
    total_reports: number;
    extracted_reports: number;
    mapped_reports: number;
    unmapped_reports: number;
    states_count: number;
  };
  has_metrics: boolean;
  latest_run: ExtractionRunSummary | null;
  summary: {
    total_runs: number;
    total_batches: number;
    total_batch_time_s: number;
    avg_llm_s: number;
    min_batch_s: number;
    max_batch_s: number;
    total_retries: number;
    total_warnings: number;
    usage: TokenUsage;
  };
  runs: ExtractionRunSummary[];
  batches: ExtractionBatchLog[];
}
