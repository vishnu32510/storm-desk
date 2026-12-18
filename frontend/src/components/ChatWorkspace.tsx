import { FormEvent, KeyboardEvent, ReactNode, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowUp,
  ChevronDown,
  ChevronUp,
  Database,
  Loader2,
  MapPin,
  Plus,
  Quote,
  Sparkles,
  Terminal,
} from "lucide-react";
import type { AdkToolCall, AskResponse, SourceCitation } from "../types";

export interface ChatTurn {
  id: string;
  question: string;
  response: AskResponse;
}

interface StarterPrompt {
  title: string;
  subtitle: string;
  question: string;
}

const STARTER_PROMPTS: StarterPrompt[] = [
  {
    title: "Texas Property Damage",
    subtitle: "Total dollar damage & highest-cost storm",
    question:
      "What is the total reported property damage in Texas and which storm had the highest?",
  },
  {
    title: "Trees onto Homes / Vehicles",
    subtitle: "Full-text FTS5 search with verbatim quotes",
    question: "Show me reports where trees fell onto houses or vehicles",
  },
  {
    title: "Death of Unknown Event",
    subtitle: "SQL NULL check across unspecified storm types",
    question: "Death of unknown event",
  },
  {
    title: "Refusal Guardrail Check",
    subtitle: "Out-of-scope insurance carrier question",
    question: "Which insurance carrier paid the most claims?",
  },
];

interface ChatWorkspaceProps {
  totalReports: number | null;
  agentModel: string;
  turns: ChatTurn[];
  activeTurnId: string | null;
  pendingQuestion: string | null;
  loading: boolean;
  error: string | null;
  selectedReportId: string | null;
  onSend: (question: string) => void;
  onNewChat: () => void;
  onSelectTurn: (turn: ChatTurn) => void;
  onSelectSource: (citation: SourceCitation) => void;
  onSelectReportId: (reportId: string) => void;
}

/** Render plain-English answer text with clean **bold** and clickable SD-XXXX badges. */
function renderFormattedAnswer(
  text: string,
  onSelectReportId: (reportId: string) => void,
): ReactNode[] {
  // Split on markdown bold (**...**) or standalone SD-XXXX report IDs
  const tokens = text.split(/(\*\*[^*]+\*\*|\bSD-\d{4}\b)/g);
  return tokens.map((tok, i) => {
    if (!tok) return null;
    if (tok.startsWith("**") && tok.endsWith("**")) {
      const inner = tok.slice(2, -2);
      if (/^SD-\d{4}$/.test(inner)) {
        return (
          <button
            key={i}
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              onSelectReportId(inner);
            }}
            className="mx-0.5 inline-flex items-center rounded bg-indigo-50 px-1.5 py-0.5 font-mono text-xs font-semibold text-indigo-700 ring-1 ring-inset ring-indigo-200 transition hover:bg-indigo-100"
            title={`Inspect full report ${inner}`}
          >
            {inner}
          </button>
        );
      }
      return (
        <strong key={i} className="font-semibold text-slate-900">
          {inner}
        </strong>
      );
    }
    if (/^SD-\d{4}$/.test(tok)) {
      return (
        <button
          key={i}
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onSelectReportId(tok);
          }}
          className="mx-0.5 inline-flex items-center rounded bg-indigo-50 px-1.5 py-0.5 font-mono text-xs font-semibold text-indigo-700 ring-1 ring-inset ring-indigo-200 transition hover:bg-indigo-100"
          title={`Inspect full report ${tok}`}
        >
          {tok}
        </button>
      );
    }
    return <span key={i}>{tok}</span>;
  });
}

function AssistantMessage({
  turn,
  isActive,
  selectedReportId,
  onSelectTurn,
  onSelectSource,
  onSelectReportId,
}: {
  turn: ChatTurn;
  isActive: boolean;
  selectedReportId: string | null;
  onSelectTurn: () => void;
  onSelectSource: (citation: SourceCitation) => void;
  onSelectReportId: (reportId: string) => void;
}) {
  const [showTrace, setShowTrace] = useState(false);
  const [showAllSources, setShowAllSources] = useState(false);

  const res = turn.response;
  const isAdk = res.query_plan?.engine === "adk";
  const toolCalls = isAdk
    ? ((res.query_plan?.tool_calls as AdkToolCall[] | undefined) ?? [])
    : [];
  const sqlCalls = toolCalls.filter(
    (c) => c.tool === "run_readonly_sql" || c.tool === "search_reports_fts",
  );

  const INITIAL_SOURCES = 3;
  const visibleSources = showAllSources
    ? res.sources
    : res.sources.slice(0, INITIAL_SOURCES);
  const hiddenSources = Math.max(0, res.sources.length - INITIAL_SOURCES);

  return (
    <div className="flex items-start gap-3">
      {/* Gemini/ChatGPT style assistant avatar */}
      <div
        className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full border shadow-sm ${
          res.not_in_data
            ? "border-amber-200 bg-amber-50 text-amber-700"
            : "border-indigo-200 bg-gradient-to-br from-indigo-600 to-blue-600 text-white"
        }`}
      >
        {res.not_in_data ? (
          <AlertTriangle className="h-4 w-4" />
        ) : (
          <Sparkles className="h-4 w-4" />
        )}
      </div>

      {/* Assistant message body */}
      <div
        onClick={onSelectTurn}
        className={`min-w-0 flex-1 cursor-pointer rounded-2xl border p-4 transition ${
          res.not_in_data
            ? isActive
              ? "border-amber-300 bg-amber-50/70 ring-1 ring-amber-200"
              : "border-amber-200 bg-amber-50/40 hover:border-amber-300"
            : isActive
              ? "border-indigo-200 bg-white shadow-sm ring-1 ring-indigo-100"
              : "border-slate-200/80 bg-white/80 hover:border-slate-300"
        }`}
      >
        {/* Main natural-language answer */}
        <div className="whitespace-pre-line text-[14.5px] leading-relaxed text-slate-800">
          {renderFormattedAnswer(res.answer, onSelectReportId)}
        </div>

        {/* Inline verbatim source quote pills */}
        {res.sources.length > 0 && (
          <div className="mt-3.5 border-t border-slate-100 pt-3">
            <div className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-400">
              <Quote className="h-3 w-3" />
              Sources ({res.sources.length})
            </div>
            <div className="flex flex-wrap gap-1.5">
              {visibleSources.map((src, idx) => {
                const isSelected = selectedReportId === src.report_id;
                return (
                  <button
                    key={`${src.report_id}-${idx}`}
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onSelectTurn();
                      onSelectSource(src);
                    }}
                    className={`group flex max-w-full items-center gap-2 rounded-lg border px-2.5 py-1.5 text-left text-xs transition ${
                      isSelected
                        ? "border-blue-500 bg-blue-50 ring-1 ring-blue-200"
                        : "border-slate-200 bg-slate-50/90 hover:border-indigo-300 hover:bg-indigo-50/40"
                    }`}
                  >
                    <span className="shrink-0 rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-white group-hover:bg-indigo-700">
                      {src.report_id}
                    </span>
                    <span className="truncate italic text-slate-600">
                      “{src.quote}”
                    </span>
                  </button>
                );
              })}
            </div>
            {hiddenSources > 0 && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  setShowAllSources((prev) => !prev);
                }}
                className="mt-2 text-xs font-medium text-indigo-600 hover:text-indigo-800 hover:underline"
              >
                {showAllSources
                  ? "Show fewer citations"
                  : `+${hiddenSources} more verbatim citations`}
              </button>
            )}
          </div>
        )}

        {/* Footer metadata bar: synced reports pill + expandable SQL trace */}
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-2.5 text-[11px] text-slate-500">
          <div className="flex flex-wrap items-center gap-2">
            <span
              className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 font-medium ${
                isActive
                  ? "bg-indigo-50 text-indigo-700"
                  : "bg-slate-100 text-slate-600"
              }`}
            >
              <MapPin className="h-3 w-3" />
              {res.reports.length}{" "}
              {res.reports.length === 1 ? "report" : "reports"}
              {isActive ? " shown on map & table" : " · click to view"}
            </span>
            {res.query_plan?.elapsed_ms !== undefined && (
              <span className="font-mono text-[10px] text-slate-400">
                {(Number(res.query_plan.elapsed_ms) / 1000).toFixed(2)}s
              </span>
            )}
          </div>

          {res.query_plan && (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                setShowTrace((prev) => !prev);
              }}
              className="inline-flex items-center gap-1 font-medium text-slate-500 hover:text-slate-800"
            >
              <Terminal className="h-3 w-3" />
              {showTrace
                ? "Hide SQL"
                : sqlCalls.length > 0
                  ? `View SQL (${sqlCalls.length})`
                  : "How this was computed"}
              {showTrace ? (
                <ChevronUp className="h-3 w-3" />
              ) : (
                <ChevronDown className="h-3 w-3" />
              )}
            </button>
          )}
        </div>

        {/* Expandable SQL & Tool Call Trace */}
        {showTrace && res.query_plan && (
          <div
            onClick={(e) => e.stopPropagation()}
            className="mt-2.5 rounded-xl bg-slate-900 p-3 text-xs text-slate-100"
          >
            {isAdk ? (
              <div className="space-y-2">
                {toolCalls.map((call, idx) => (
                  <div
                    key={idx}
                    className="rounded-lg border border-slate-700/80 bg-slate-950/70 p-2"
                  >
                    <div className="mb-1 flex items-center justify-between gap-2 font-mono text-[10px]">
                      <span className="font-semibold text-indigo-300">
                        {idx + 1}. {call.tool}
                      </span>
                      <span className="text-slate-400">
                        {call.tool === "run_readonly_sql" &&
                          `${call.row_count ?? 0} rows · ${call.duration_ms ?? 0} ms`}
                        {call.tool === "search_reports_fts" &&
                          `${call.row_count ?? 0} matches · ${call.duration_ms ?? 0} ms`}
                        {call.tool === "select_citations" &&
                          `${call.report_ids_count ?? 0} cited · ${call.cited_field ?? "auto"}`}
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
                      <div className="mt-1 font-mono text-[10px] text-amber-300">
                        Error (auto-repaired): {call.error}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            ) : (
              <pre className="overflow-x-auto font-mono text-[11px] leading-relaxed">
                {JSON.stringify(res.query_plan, null, 2)}
              </pre>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

export function ChatWorkspace({
  totalReports,
  agentModel,
  turns,
  activeTurnId,
  pendingQuestion,
  loading,
  error,
  selectedReportId,
  onSend,
  onNewChat,
  onSelectTurn,
  onSelectSource,
  onSelectReportId,
}: ChatWorkspaceProps) {
  const [draft, setDraft] = useState("");
  const scrollEndRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    scrollEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns.length, pendingQuestion, loading]);

  const submitDraft = () => {
    const trimmed = draft.trim();
    if (!trimmed || loading) return;
    setDraft("");
    if (textareaRef.current) {
      textareaRef.current.style.height = "auto";
    }
    onSend(trimmed);
  };

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    submitDraft();
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submitDraft();
    }
  };

  const hasConversation = turns.length > 0 || Boolean(pendingQuestion);

  return (
    <div className="flex h-[calc(100vh-110px)] min-h-[620px] flex-col overflow-hidden rounded-2xl border border-slate-200 bg-slate-50/70 shadow-sm">
      {/* Subtle Chat Header Bar */}
      <div className="flex items-center justify-between border-b border-slate-200 bg-white px-4 py-2.5">
        <div className="flex items-center gap-2">
          <div className="flex h-6 w-6 items-center justify-center rounded-full bg-gradient-to-br from-indigo-600 to-blue-600 text-white">
            <Sparkles className="h-3.5 w-3.5" />
          </div>
          <span className="text-sm font-semibold text-slate-900">
            Storm Desk Chat
          </span>
          <span className="hidden rounded-full bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-700 sm:inline-flex">
            Google ADK · {agentModel}
          </span>
        </div>

        <button
          type="button"
          onClick={onNewChat}
          disabled={!hasConversation && !error}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 transition hover:border-slate-300 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
          title="Start a fresh conversation and reset the table & map"
        >
          <Plus className="h-3.5 w-3.5" />
          New chat
        </button>
      </div>

      {/* Scrollable Message Thread OR Centered Gemini/ChatGPT Empty State */}
      <div className="flex-1 overflow-y-auto px-4 py-5 sm:px-5">
        {!hasConversation ? (
          <div className="mx-auto flex h-full max-w-lg flex-col items-center justify-center text-center">
            <div className="mb-4 flex h-12 w-12 items-center justify-center rounded-2xl bg-gradient-to-br from-indigo-600 to-blue-600 text-white shadow-md">
              <Sparkles className="h-6 w-6" />
            </div>
            <h2 className="text-xl font-bold tracking-tight text-slate-900">
              Ask anything about 2025 US storms
            </h2>
            <p className="mt-1.5 max-w-md text-xs leading-relaxed text-slate-500">
              Powered by Google ADK over{" "}
              {totalReports ? `${totalReports} ` : ""}NOAA storm reports. Every
              calculation runs in read-only SQLite and cites exact verbatim
              quotes. Ask follow-ups naturally.
            </p>

            <div className="mt-6 grid w-full grid-cols-1 gap-2.5 sm:grid-cols-2">
              {STARTER_PROMPTS.map((starter) => (
                <button
                  key={starter.title}
                  type="button"
                  onClick={() => onSend(starter.question)}
                  className="group rounded-xl border border-slate-200 bg-white p-3.5 text-left shadow-sm transition hover:border-indigo-300 hover:bg-indigo-50/40"
                >
                  <div className="text-xs font-semibold text-slate-900 group-hover:text-indigo-700">
                    {starter.title}
                  </div>
                  <div className="mt-0.5 text-[11px] text-slate-500">
                    {starter.subtitle}
                  </div>
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="mx-auto max-w-2xl space-y-5">
            {turns.map((turn) => (
              <div key={turn.id} className="space-y-3">
                {/* User Message Bubble */}
                <div className="flex justify-end">
                  <div className="max-w-[85%] rounded-2xl rounded-br-md bg-slate-900 px-4 py-2.5 text-sm leading-relaxed text-white shadow-sm">
                    {turn.question}
                  </div>
                </div>

                {/* Assistant Sourced Message */}
                <AssistantMessage
                  turn={turn}
                  isActive={turn.id === activeTurnId}
                  selectedReportId={selectedReportId}
                  onSelectTurn={() => onSelectTurn(turn)}
                  onSelectSource={onSelectSource}
                  onSelectReportId={onSelectReportId}
                />
              </div>
            ))}

            {/* Optimistic Pending User Message + Animated Thinking Bubble */}
            {loading && pendingQuestion && (
              <div className="space-y-3">
                <div className="flex justify-end">
                  <div className="max-w-[85%] rounded-2xl rounded-br-md bg-slate-900 px-4 py-2.5 text-sm leading-relaxed text-white shadow-sm">
                    {pendingQuestion}
                  </div>
                </div>
                <div className="flex items-start gap-3">
                  <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-indigo-600 to-blue-600 text-white shadow-sm">
                    <Sparkles className="h-4 w-4 animate-pulse" />
                  </div>
                  <div className="flex items-center gap-2.5 rounded-2xl border border-indigo-100 bg-white px-4 py-3 text-xs font-medium text-slate-600 shadow-sm">
                    <Loader2 className="h-4 w-4 animate-spin text-indigo-600" />
                    <span>Querying read-only SQLite &amp; grounding quotes…</span>
                  </div>
                </div>
              </div>
            )}

            {error && (
              <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs font-medium text-red-800">
                {error}
              </div>
            )}

            <div ref={scrollEndRef} />
          </div>
        )}
      </div>

      {/* Sticky Bottom ChatGPT / Gemini Pill Composer */}
      <div className="border-t border-slate-200 bg-white px-4 py-3">
        <form
          onSubmit={handleSubmit}
          className="mx-auto flex max-w-2xl items-end gap-2 rounded-2xl border border-slate-300 bg-slate-50/70 px-3.5 py-2 shadow-sm transition focus-within:border-indigo-500 focus-within:bg-white focus-within:ring-2 focus-within:ring-indigo-100"
        >
          <textarea
            ref={textareaRef}
            rows={1}
            value={draft}
            onChange={(e) => {
              setDraft(e.target.value);
              e.target.style.height = "auto";
              e.target.style.height = `${Math.min(e.target.scrollHeight, 120)}px`;
            }}
            onKeyDown={handleKeyDown}
            placeholder={
              hasConversation
                ? "Ask a follow-up question…"
                : "Message Storm Desk…"
            }
            className="max-h-[120px] flex-1 resize-none bg-transparent py-1 text-sm text-slate-900 placeholder:text-slate-400 focus:outline-none"
          />
          <button
            type="submit"
            disabled={loading || !draft.trim()}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-slate-900 text-white transition hover:bg-indigo-600 disabled:cursor-not-allowed disabled:bg-slate-300"
            title="Send message (Enter)"
            aria-label="Send message"
          >
            {loading ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <ArrowUp className="h-4 w-4" />
            )}
          </button>
        </form>
        <div className="mt-1.5 flex items-center justify-center gap-1.5 text-[10px] text-slate-400">
          <Database className="h-3 w-3" />
          <span>
            Read-only SQLite + FTS5 · All math computed in SQL · Verbatim NOAA
            quotes only
          </span>
        </div>
      </div>
    </div>
  );
}
