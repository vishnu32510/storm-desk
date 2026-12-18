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

export interface AskResponse {
  question: string;
  answer: string;
  mode: "analytical" | "retrieval" | "unanswerable";
  not_in_data: boolean;
  planner_used: string;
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
  extract_model: string;
  total_reports: number;
  extracted_reports: number;
  mapped_reports: number;
  unmapped_reports: number;
  states_count: number;
  min_date: string | null;
  max_date: string | null;
}
