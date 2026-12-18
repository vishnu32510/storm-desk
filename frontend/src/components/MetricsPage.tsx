import { useEffect, useMemo, useState } from "react";
import {
  Activity,
  ArrowLeft,
  CheckCircle2,
  Clock,
  Cpu,
  Database,
  RefreshCw,
  ShieldAlert,
} from "lucide-react";
import type { MetricsResponse, RetryDetail } from "../types";

interface MetricsPageProps {
  onBack: () => void;
}

export function MetricsPage({ onBack }: MetricsPageProps) {
  const [data, setData] = useState<MetricsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadMetrics = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch("/api/metrics");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setData(await res.json());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load metrics.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadMetrics();
  }, []);

  const maxBatchSec = useMemo(() => {
    if (!data || data.batches.length === 0) return 1;
    return Math.max(...data.batches.map((b) => b.total_batch_duration_s), 0.1);
  }, [data]);

  const allRetries = useMemo(() => {
    if (!data) return [];
    const out: Array<RetryDetail & { run_id: string; batch_index: number }> = [];
    for (const b of data.batches) {
      for (const rd of b.retry_details ?? []) {
        out.push({ ...rd, run_id: b.run_id, batch_index: b.batch_index });
      }
    }
    return out;
  }, [data]);

  return (
    <main className="mx-auto max-w-7xl space-y-5 px-4 py-6 sm:px-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={onBack}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Back to Storm Desk
          </button>
          <div>
            <h2 className="text-lg font-bold text-slate-900">
              Extraction Pipeline Telemetry
            </h2>
            <p className="text-xs text-slate-500">
              Loaded from git-tracked <code>extraction_runs.jsonl</code> → SQLite{" "}
              <code>extraction_runs</code> &amp; <code>extraction_batches</code>
            </p>
          </div>
        </div>

        <button
          type="button"
          onClick={loadMetrics}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">
          {error}
        </div>
      )}

      {data && !data.has_metrics && (
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-center shadow-sm">
          <Activity className="mx-auto h-8 w-8 text-slate-400" />
          <h3 className="mt-3 text-base font-semibold text-slate-900">
            No extraction telemetry logged yet
          </h3>
          <p className="mt-1 text-sm text-slate-600">
            Run the extraction pipeline once to populate <code>records.jsonl</code> and{" "}
            <code>data/metrics/extraction_runs.jsonl</code>, then restart <code>./scripts/start.sh</code>:
          </p>
          <pre className="mx-auto mt-4 inline-block rounded-lg bg-slate-900 px-4 py-2.5 text-xs text-slate-100">
            uv run python -m extraction.extract --provider gemini --batch-size 5
          </pre>
        </div>
      )}

      {data && data.has_metrics && (
        <>
          {/* KPI Summary Cards */}
          <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium text-slate-500">
                <span>Extracted Records</span>
                <Database className="h-4 w-4 text-emerald-600" />
              </div>
              <div className="mt-2 text-2xl font-bold text-slate-900">
                {data.dataset.extracted_reports} / {data.dataset.total_reports}
              </div>
              <div className="mt-1 text-xs text-slate-500">
                {data.dataset.mapped_reports} mapped · {data.dataset.unmapped_reports} no coords
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium text-slate-500">
                <span>Batch Latency</span>
                <Clock className="h-4 w-4 text-blue-600" />
              </div>
              <div className="mt-2 text-2xl font-bold text-slate-900">
                {data.latest_run
                  ? `${data.latest_run.total_duration_s.toFixed(1)}s`
                  : `${data.summary.total_batch_time_s.toFixed(1)}s`}
              </div>
              <div className="mt-1 text-xs text-slate-500">
                Avg LLM: {data.summary.avg_llm_s}s/batch ·{" "}
                {data.latest_run ? `${data.latest_run.rows_per_sec} rows/s` : `${data.summary.total_batches} batches`}
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium text-slate-500">
                <span>Validator Retries</span>
                <ShieldAlert className="h-4 w-4 text-amber-600" />
              </div>
              <div className="mt-2 text-2xl font-bold text-slate-900">
                {data.summary.total_retries}
              </div>
              <div className="mt-1 text-xs text-slate-500">
                {data.summary.total_warnings} soft audit warnings flagged
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium text-slate-500">
                <span>Total Tokens</span>
                <Cpu className="h-4 w-4 text-violet-600" />
              </div>
              <div className="mt-2 text-2xl font-bold text-slate-900">
                {data.summary.usage.total_tokens.toLocaleString()}
              </div>
              <div className="mt-1 text-xs text-slate-500">
                In: {data.summary.usage.prompt_tokens.toLocaleString()} · Out:{" "}
                {data.summary.usage.completion_tokens.toLocaleString()}
                {data.summary.usage.thoughts_tokens > 0
                  ? ` · Think: ${data.summary.usage.thoughts_tokens.toLocaleString()}`
                  : ""}
              </div>
            </div>
          </section>

          {/* Run Summaries Table */}
          {data.runs.length > 0 && (
            <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
              <div className="border-b border-slate-200 bg-slate-50 px-4 py-2.5">
                <h3 className="text-sm font-semibold text-slate-800">
                  Extraction Runs ({data.runs.length})
                </h3>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-50 text-[11px] font-semibold uppercase text-slate-500">
                    <tr>
                      <th className="px-4 py-2.5">Run ID</th>
                      <th className="px-4 py-2.5">Model</th>
                      <th className="px-4 py-2.5">Prompt SHA</th>
                      <th className="px-4 py-2.5 text-right">Reports</th>
                      <th className="px-4 py-2.5 text-right">Total Time</th>
                      <th className="px-4 py-2.5 text-right">Avg / Batch</th>
                      <th className="px-4 py-2.5 text-right">Throughput</th>
                      <th className="px-4 py-2.5 text-right">Retries</th>
                      <th className="px-4 py-2.5 text-right">Tokens</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {data.runs.map((r) => (
                      <tr key={r.run_id} className="hover:bg-slate-50">
                        <td className="px-4 py-2.5 font-mono font-semibold text-slate-800">
                          {r.run_id}
                        </td>
                        <td className="px-4 py-2.5 text-slate-700">
                          {r.provider} / <span className="font-medium">{r.model}</span>
                        </td>
                        <td className="px-4 py-2.5 font-mono text-slate-500">
                          {r.prompt_sha256 ?? "—"}
                        </td>
                        <td className="px-4 py-2.5 text-right font-medium text-slate-800">
                          {r.processed_reports} ({r.total_valid_in_jsonl} valid)
                        </td>
                        <td className="px-4 py-2.5 text-right text-slate-700">
                          {r.total_duration_s.toFixed(2)}s
                        </td>
                        <td className="px-4 py-2.5 text-right text-slate-700">
                          {r.avg_batch_duration_s.toFixed(2)}s
                        </td>
                        <td className="px-4 py-2.5 text-right text-slate-700">
                          {r.rows_per_sec} rows/s
                        </td>
                        <td className="px-4 py-2.5 text-right text-slate-700">
                          {r.total_retries}
                        </td>
                        <td className="px-4 py-2.5 text-right font-mono text-slate-700">
                          {r.usage.total_tokens.toLocaleString()}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {/* Per-Batch Timing Table with Inline Latency Bars */}
          {data.batches.length > 0 && (
            <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
              <div className="flex items-center justify-between border-b border-slate-200 bg-slate-50 px-4 py-2.5">
                <h3 className="text-sm font-semibold text-slate-800">
                  Per-Batch Timing ({data.batches.length} batches)
                </h3>
                <span className="text-xs text-slate-500">
                  Min: {data.summary.min_batch_s}s · Max: {data.summary.max_batch_s}s
                </span>
              </div>
              <div className="max-h-[420px] overflow-auto">
                <table className="w-full text-left text-xs">
                  <thead className="sticky top-0 bg-slate-50 text-[11px] font-semibold uppercase text-slate-500 shadow-[inset_0_-1px_0_0_#e2e8f0]">
                    <tr>
                      <th className="px-3 py-2.5">Batch</th>
                      <th className="px-3 py-2.5">Report Range</th>
                      <th className="px-3 py-2.5">Latency Bar</th>
                      <th className="px-3 py-2.5 text-right">LLM (s)</th>
                      <th className="px-3 py-2.5 text-right">Total (s)</th>
                      <th className="px-3 py-2.5 text-center">Valid</th>
                      <th className="px-3 py-2.5 text-center">Retries</th>
                      <th className="px-3 py-2.5 text-right">Tokens</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {data.batches.map((b, idx) => {
                      const pct = Math.max(4, Math.round((b.total_batch_duration_s / maxBatchSec) * 100));
                      const range =
                        b.report_ids.length > 0
                          ? `${b.report_ids[0]}..${b.report_ids[b.report_ids.length - 1]}`
                          : "—";
                      return (
                        <tr key={`${b.run_id}-${b.batch_index}-${idx}`} className="hover:bg-slate-50">
                          <td className="px-3 py-2 font-mono font-semibold text-slate-800">
                            {b.batch_index}/{b.total_batches}
                          </td>
                          <td className="px-3 py-2 font-mono text-slate-600">{range}</td>
                          <td className="w-48 px-3 py-2">
                            <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-100">
                              <div
                                className={`h-full rounded-full ${
                                  b.retry_count > 0 ? "bg-amber-500" : "bg-blue-600"
                                }`}
                                style={{ width: `${pct}%` }}
                              />
                            </div>
                          </td>
                          <td className="px-3 py-2 text-right font-mono text-slate-700">
                            {b.llm_duration_s.toFixed(2)}s
                          </td>
                          <td className="px-3 py-2 text-right font-mono font-medium text-slate-900">
                            {b.total_batch_duration_s.toFixed(2)}s
                          </td>
                          <td className="px-3 py-2 text-center">
                            <span
                              className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 font-semibold ${
                                b.valid_count === b.batch_size
                                  ? "bg-emerald-50 text-emerald-700"
                                  : "bg-red-50 text-red-700"
                              }`}
                            >
                              {b.valid_count}/{b.batch_size}
                            </span>
                          </td>
                          <td className="px-3 py-2 text-center text-slate-700">
                            {b.retry_count}
                          </td>
                          <td className="px-3 py-2 text-right font-mono text-slate-600">
                            {b.usage.total_tokens.toLocaleString()}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {/* Deterministic Validator Retries Log */}
          {allRetries.length > 0 && (
            <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
              <div className="border-b border-slate-200 bg-slate-50 px-4 py-2.5">
                <h3 className="text-sm font-semibold text-slate-800">
                  Deterministic Validator Retries ({allRetries.length})
                </h3>
              </div>
              <div className="divide-y divide-slate-100">
                {allRetries.map((item, i) => (
                  <div key={`${item.report_id}-${item.attempt}-${i}`} className="flex items-start justify-between gap-4 px-4 py-3 text-xs">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="rounded bg-slate-900 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-white">
                          {item.report_id}
                        </span>
                        <span className="text-slate-500">
                          Batch {item.batch_index} · Attempt {item.attempt}
                        </span>
                      </div>
                      <ul className="mt-1 list-disc pl-4 text-slate-700">
                        {item.trigger_errors.map((err, ei) => (
                          <li key={ei}>{err}</li>
                        ))}
                      </ul>
                    </div>
                    <span
                      className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2.5 py-0.5 font-semibold ${
                        item.resolved
                          ? "bg-emerald-100 text-emerald-800"
                          : "bg-red-100 text-red-800"
                      }`}
                    >
                      {item.resolved ? (
                        <>
                          <CheckCircle2 className="h-3.5 w-3.5" /> Fixed
                        </>
                      ) : (
                        "Unresolved"
                      )}
                    </span>
                  </div>
                ))}
              </div>
            </section>
          )}
        </>
      )}
    </main>
  );
}
