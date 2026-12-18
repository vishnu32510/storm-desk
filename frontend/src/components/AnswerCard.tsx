import { useEffect, useState } from "react";
import {
  AlertTriangle,
  Bot,
  Calculator,
  ChevronDown,
  ChevronUp,
  FileSearch,
  Quote,
} from "lucide-react";
import type { AdkToolCall, AskResponse, SourceCitation } from "../types";

interface AnswerCardProps {
  response: AskResponse;
  selectedReportId: string | null;
  onSelectSource: (citation: SourceCitation) => void;
}

export function AnswerCard({
  response,
  selectedReportId,
  onSelectSource,
}: AnswerCardProps) {
  const [showPlan, setShowPlan] = useState(false);
  const [showAllSources, setShowAllSources] = useState(false);

  useEffect(() => {
    setShowAllSources(false);
  }, [response]);

  const INITIAL_SOURCES = 6;
  const visibleSources = showAllSources
    ? response.sources
    : response.sources.slice(0, INITIAL_SOURCES);
  const hiddenCount = Math.max(0, response.sources.length - INITIAL_SOURCES);

  const isAdk = response.query_plan?.engine === "adk";
  const isDirect = response.query_plan?.engine === "direct";
  const hasToolTrace = isAdk || isDirect;
  const toolCalls = hasToolTrace
    ? ((response.query_plan?.tool_calls as AdkToolCall[] | undefined) ?? [])
    : [];

  const badge = response.not_in_data
    ? {
        label: "Not in the Data",
        cls: "bg-amber-100 text-amber-900 border-amber-200",
        Icon: AlertTriangle,
      }
    : isDirect
      ? {
          label: "Direct Tool Call (SQL + FTS5)",
          cls: "bg-emerald-100 text-emerald-900 border-emerald-200",
          Icon: Bot,
        }
      : isAdk
        ? {
            label: "ADK SQL Agent",
            cls: "bg-indigo-100 text-indigo-900 border-indigo-200",
            Icon: Bot,
          }
        : response.mode === "analytical"
          ? {
              label: "Deterministic Calculation",
              cls: "bg-emerald-100 text-emerald-900 border-emerald-200",
              Icon: Calculator,
            }
          : {
              label: "Full-Text Search",
              cls: "bg-blue-100 text-blue-900 border-blue-200",
              Icon: FileSearch,
            };

  const BadgeIcon = badge.Icon;

  return (
    <section
      className={`rounded-xl border p-5 shadow-sm transition-colors ${
        response.not_in_data
          ? "border-amber-200 bg-amber-50/50"
          : "border-slate-200 bg-white"
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 pb-3">
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold ${badge.cls}`}
          >
            <BadgeIcon className="h-3.5 w-3.5" />
            {badge.label}
          </span>
          <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-600">
            {isDirect ? "Engine" : isAdk ? "Agent" : "Planner"}: {response.planner_used}
          </span>
        </div>

        {response.query_plan && (
          <button
            type="button"
            onClick={() => setShowPlan((prev) => !prev)}
            className="inline-flex items-center gap-1 text-xs font-medium text-slate-500 hover:text-slate-800"
          >
            {showPlan ? (
              <>
                Hide query plan <ChevronUp className="h-3.5 w-3.5" />
              </>
            ) : (
              <>
                How this was computed <ChevronDown className="h-3.5 w-3.5" />
              </>
            )}
          </button>
        )}
      </div>

      <p className="text-base font-medium leading-relaxed text-slate-900">
        {response.answer}
      </p>

      {response.sources.length > 0 && (
        <div className="mt-4 border-t border-slate-100 pt-3">
          <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500">
            <Quote className="h-3.5 w-3.5" />
            Sources ({response.sources.length} verbatim{" "}
            {response.sources.length === 1 ? "citation" : "citations"} — click any to
            inspect full report)
          </div>
          <div className="flex flex-wrap gap-2">
            {visibleSources.map((src, idx) => {
              const isSelected = selectedReportId === src.report_id;
              return (
                <button
                  key={`${src.report_id}-${idx}`}
                  type="button"
                  onClick={() => onSelectSource(src)}
                  className={`group flex max-w-full items-start gap-2 rounded-lg border px-3 py-2 text-left text-xs transition ${
                    isSelected
                      ? "border-blue-500 bg-blue-50 ring-2 ring-blue-200"
                      : "border-slate-200 bg-slate-50 hover:border-blue-300 hover:bg-blue-50/50"
                  }`}
                >
                  <span className="shrink-0 rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-white group-hover:bg-blue-700">
                    {src.report_id}
                  </span>
                  <div className="min-w-0">
                    <div className="font-medium text-slate-700">
                      {src.county}, {src.state}{" "}
                      <span className="font-normal text-slate-400">· {src.date}</span>
                    </div>
                    <div className="mt-0.5 line-clamp-2 italic text-slate-600">
                      “{src.quote}”
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
          {hiddenCount > 0 && (
            <button
              type="button"
              onClick={() => setShowAllSources((prev) => !prev)}
              className="mt-2.5 text-xs font-semibold text-blue-600 hover:text-blue-800 hover:underline"
            >
              {showAllSources
                ? "Show fewer sources"
                : `Show all ${response.sources.length} sources (+${hiddenCount} more)`}
            </button>
          )}
        </div>
      )}

      {showPlan && response.query_plan && (
        <div className="mt-4 rounded-lg border border-slate-200 bg-slate-900 p-3 text-xs text-slate-100">
          {hasToolTrace ? (
            <div className="space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2 font-semibold text-slate-300">
                <span>
                  {isDirect
                    ? "Direct Tool-Calling Trace (native HTTP + read-only SQLite/FTS5)"
                    : "Google ADK Tool Trace (read-only sandboxed SQLite + FTS5)"}
                </span>
                <span className="font-mono text-[11px] font-normal text-slate-400">
                  {toolCalls.length} tool{" "}
                  {toolCalls.length === 1 ? "call" : "calls"} ·{" "}
                  {String(response.query_plan.elapsed_ms ?? "")} ms
                </span>
              </div>
              {toolCalls.map((call, i) => (
                <div
                  key={i}
                  className="rounded border border-slate-700/80 bg-slate-950/70 p-2.5"
                >
                  <div className="mb-1 flex flex-wrap items-center justify-between gap-2 text-[11px]">
                    <span className="font-mono font-semibold text-indigo-300">
                      {i + 1}. {call.tool}
                    </span>
                    <span className="font-mono text-slate-400">
                      {call.tool === "run_readonly_sql" &&
                        `${call.row_count ?? 0} rows · ${call.duration_ms ?? 0} ms`}
                      {call.tool === "search_reports_fts" &&
                        `${call.row_count ?? 0} matches · ${call.duration_ms ?? 0} ms`}
                      {call.tool === "select_citations" &&
                        `${call.report_ids_count ?? 0} cited · field=${call.cited_field ?? "auto"}`}
                    </span>
                  </div>
                  {call.sql && (
                    <pre className="overflow-x-auto whitespace-pre-wrap font-mono text-[11px] text-emerald-300">
                      {call.sql}
                    </pre>
                  )}
                  {call.fts_query && (
                    <pre className="overflow-x-auto whitespace-pre-wrap font-mono text-[11px] text-sky-300">
                      FTS5 MATCH: {call.fts_query}
                      {call.state ? ` (state=${call.state})` : ""}
                    </pre>
                  )}
                  {call.error && (
                    <div className="mt-1 font-mono text-[11px] text-amber-300">
                      Error (auto-repaired): {call.error}
                    </div>
                  )}
                </div>
              ))}
            </div>
          ) : (
            <>
              <div className="mb-1.5 font-semibold text-slate-300">
                Structured Query Plan (executed deterministically in SQLite/FTS5)
              </div>
              <pre className="overflow-x-auto font-mono text-[11px] leading-relaxed">
                {JSON.stringify(response.query_plan, null, 2)}
              </pre>
            </>
          )}
        </div>
      )}
    </section>
  );
}
