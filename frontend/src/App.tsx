import { FormEvent, useEffect, useState } from "react";
import {
  Activity,
  Bot,
  CloudLightning,
  LayoutPanelTop,
  Loader2,
  Map as MapIcon,
  RotateCcw,
  Search,
  ShieldCheck,
  Smartphone,
  Table as TableIcon,
  Zap,
} from "lucide-react";

const APP_STORE_URL = "https://apps.apple.com/us/app/storm-desk/id6849604162";
import { AnswerCard } from "./components/AnswerCard";
import { ChatTurn, ChatWorkspace } from "./components/ChatWorkspace";
import { MetricsPage } from "./components/MetricsPage";
import { ReportDrawer } from "./components/ReportDrawer";
import { ReportsTable } from "./components/ReportsTable";
import { StormMap } from "./components/StormMap";
import type {
  AskResponse,
  HealthResponse,
  LlmProviderId,
  MapStats,
  ModelsCatalogResponse,
  ProviderCatalogEntry,
  QaEngine,
  SourceCitation,
  StormReport,
} from "./types";

const SAMPLE_QUESTIONS: Array<{ label: string; question: string }> = [
  {
    label: "Total & Highest Damage",
    question:
      "What is the total reported property damage in Texas and which storm had the highest?",
  },
  {
    label: "Text Search (Trees/Homes)",
    question: "Show me reports where trees fell onto houses or vehicles",
  },
  {
    label: "Biggest Hail",
    question: "What was the largest hail size reported?",
  },
  {
    label: "Refusal Check (Unanswerable)",
    question: "Which insurance carrier paid the most claims?",
  },
];

type EvidenceView = "split" | "map" | "table";

function makeSessionId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `chat-${crypto.randomUUID().slice(0, 12)}`;
  }
  return `chat-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

export default function App() {
  const [route, setRoute] = useState<string>(() => window.location.pathname);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [providers, setProviders] = useState<ProviderCatalogEntry[]>([]);
  const [selectedProvider, setSelectedProvider] = useState<LlmProviderId | "">("");
  const [selectedModel, setSelectedModel] = useState<string>("");
  const [engine, setEngine] = useState<QaEngine>("adk");
  const [evidenceView, setEvidenceView] = useState<EvidenceView>("split");

  // ADK Chat state
  const [sessionId, setSessionId] = useState<string>(() => makeSessionId());
  const [chatTurns, setChatTurns] = useState<ChatTurn[]>([]);
  const [activeTurnId, setActiveTurnId] = useState<string | null>(null);
  const [pendingQuestion, setPendingQuestion] = useState<string | null>(null);

  // Fast Planner state
  const [question, setQuestion] = useState("");
  const [answerResponse, setAnswerResponse] = useState<AskResponse | null>(null);

  // Shared loading / error / evidence panel state
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reports, setReports] = useState<StormReport[]>([]);
  const [mapStats, setMapStats] = useState<MapStats>({
    total_matching: 0,
    mapped_count: 0,
    unmapped_count: 0,
  });
  const [selectedReport, setSelectedReport] = useState<StormReport | null>(null);
  const [highlightedSourceQuotes, setHighlightedSourceQuotes] = useState<string[]>([]);

  const navigate = (path: string) => {
    if (window.location.pathname !== path) {
      window.history.pushState({}, "", path);
    }
    setRoute(path);
  };

  useEffect(() => {
    const onPop = () => setRoute(window.location.pathname);
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const loadAllReports = async () => {
    try {
      const [hRes, rRes, mRes] = await Promise.all([
        fetch("/api/health"),
        fetch("/api/reports?limit=500"),
        fetch("/api/models"),
      ]);
      if (hRes.ok) {
        const hData: HealthResponse = await hRes.json();
        setHealth(hData);
        if (hData.adk_available === false) {
          setEngine("planner");
        }
      }
      if (mRes.ok) {
        const mData: ModelsCatalogResponse = await mRes.json();
        setProviders(mData.providers);
        setSelectedProvider((prev) => {
          if (prev && mData.providers.some((p) => p.id === prev)) return prev;
          const def = mData.providers.find((p) => p.id === mData.default_provider);
          return def ? def.id : (mData.providers[0]?.id ?? "");
        });
        setSelectedModel((prev) => {
          if (prev) return prev;
          return mData.default_model && mData.default_model !== "heuristic"
            ? mData.default_model
            : (mData.providers[0]?.default_model ?? "");
        });
      }
      if (rRes.ok) {
        const data = await rRes.json();
        setReports(data.reports);
        setMapStats(data.map_stats);
      }
    } catch {
      setError("Could not connect to Storm Desk API on /api. Is the backend running?");
    }
  };

  const activeProviderEntry =
    providers.find((p) => p.id === selectedProvider) ?? providers[0] ?? null;

  const handleProviderChange = (nextProvider: LlmProviderId) => {
    setSelectedProvider(nextProvider);
    const entry = providers.find((p) => p.id === nextProvider);
    if (entry) {
      setSelectedModel(entry.default_model);
    }
  };

  useEffect(() => {
    loadAllReports();
  }, []);

  const selectTurn = (turn: ChatTurn) => {
    setActiveTurnId(turn.id);
    setReports(turn.response.reports);
    setMapStats(turn.response.map_stats);
    setSelectedReport(null);
    setHighlightedSourceQuotes([]);
  };

  const handleEngineSwitch = (next: QaEngine) => {
    setEngine(next);
    setError(null);
    setSelectedReport(null);
    setHighlightedSourceQuotes([]);
    if (next === "adk") {
      const active = chatTurns.find((t) => t.id === activeTurnId) ?? chatTurns[chatTurns.length - 1];
      if (active) {
        setReports(active.response.reports);
        setMapStats(active.response.map_stats);
      } else {
        loadAllReports();
      }
    } else if (answerResponse) {
      setReports(answerResponse.reports);
      setMapStats(answerResponse.map_stats);
    } else {
      loadAllReports();
    }
  };

  const runAdkChat = async (q: string) => {
    const trimmed = q.trim();
    if (!trimmed || loading) return;
    setPendingQuestion(trimmed);
    setLoading(true);
    setError(null);
    setSelectedReport(null);
    setHighlightedSourceQuotes([]);

    try {
      const res = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question: trimmed,
          engine: "adk",
          session_id: sessionId,
          provider: selectedProvider || undefined,
          model: selectedModel || undefined,
        }),
      });
      if (!res.ok) {
        throw new Error(`API returned HTTP ${res.status}`);
      }
      const data: AskResponse = await res.json();
      const turn: ChatTurn = {
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        question: trimmed,
        response: data,
      };
      setChatTurns((prev) => [...prev, turn]);
      setActiveTurnId(turn.id);
      setReports(data.reports);
      setMapStats(data.map_stats);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to run query.");
    } finally {
      setLoading(false);
      setPendingQuestion(null);
    }
  };

  const runFastPlanner = async (q: string) => {
    const trimmed = q.trim();
    if (!trimmed || loading) return;
    setQuestion(trimmed);
    setLoading(true);
    setError(null);
    setSelectedReport(null);
    setHighlightedSourceQuotes([]);

    try {
      const res = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question: trimmed,
          engine: "planner",
          provider: selectedProvider || undefined,
          model: selectedModel || undefined,
        }),
      });
      if (!res.ok) {
        throw new Error(`API returned HTTP ${res.status}`);
      }
      const data: AskResponse = await res.json();
      setAnswerResponse(data);
      setReports(data.reports);
      setMapStats(data.map_stats);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to run query.");
    } finally {
      setLoading(false);
    }
  };

  const handlePlannerSubmit = (e: FormEvent) => {
    e.preventDefault();
    runFastPlanner(question);
  };

  const handleNewChat = () => {
    const prevSession = sessionId;
    if (chatTurns.length > 0) {
      fetch(`/api/sessions/${encodeURIComponent(prevSession)}`, {
        method: "DELETE",
      }).catch(() => { });
    }
    setSessionId(makeSessionId());
    setChatTurns([]);
    setActiveTurnId(null);
    setPendingQuestion(null);
    setSelectedReport(null);
    setHighlightedSourceQuotes([]);
    setError(null);
    loadAllReports();
  };

  const handlePlannerReset = () => {
    setQuestion("");
    setAnswerResponse(null);
    setSelectedReport(null);
    setHighlightedSourceQuotes([]);
    setError(null);
    loadAllReports();
  };

  const openReportById = async (reportId: string, quotes: string[] = []) => {
    setHighlightedSourceQuotes(quotes);
    const inList = reports.find((r) => r.id === reportId);
    if (inList) {
      setSelectedReport(inList);
      return;
    }
    try {
      const res = await fetch(`/api/reports/${encodeURIComponent(reportId)}`);
      if (res.ok) {
        setSelectedReport(await res.json());
      }
    } catch {
      // ignore
    }
  };

  const handleSelectSource = (citation: SourceCitation) => {
    openReportById(citation.report_id, [citation.quote]);
  };

  const handleSelectReport = (rep: StormReport) => {
    setHighlightedSourceQuotes(rep.matched_quotes ?? []);
    setSelectedReport(rep);
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      {/* Top Header */}
      <header className="sticky top-0 z-20 border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-2 px-4 py-2.5 sm:px-5 lg:flex-nowrap">
          <div className="flex min-w-0 items-center gap-2.5">
            <button
              type="button"
              onClick={() => navigate("/")}
              className="flex shrink-0 items-center gap-2 text-left"
            >
              <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-slate-900 text-white shadow-sm">
                <CloudLightning className="h-4 w-4" />
              </div>
              <div className="leading-tight">
                <h1 className="text-sm font-bold tracking-tight text-slate-900">
                  Storm Desk
                </h1>
                <p className="hidden text-[11px] text-slate-500 xl:block">
                  Source-grounded over {health ? `${health.total_reports} ` : ""}NOAA reports
                </p>
              </div>
            </button>

            {route !== "/metrics" && (
              <div className="flex min-w-0 items-center gap-1.5">
                <div className="inline-flex shrink-0 rounded-lg border border-slate-200 bg-slate-100 p-0.5 text-xs font-medium">
                  <button
                    type="button"
                    onClick={() => handleEngineSwitch("adk")}
                    disabled={health?.adk_available === false}
                    className={`inline-flex items-center gap-1 whitespace-nowrap rounded-md px-2 py-1 transition ${
                      engine === "adk"
                        ? "bg-white text-indigo-700 shadow-sm"
                        : "text-slate-600 hover:text-slate-900 disabled:cursor-not-allowed disabled:opacity-50"
                    }`}
                    title="Multi-turn Google ADK SQL + FTS5 chat assistant"
                  >
                    <Bot className="h-3.5 w-3.5" />
                    ADK Chat
                  </button>
                  <button
                    type="button"
                    onClick={() => handleEngineSwitch("planner")}
                    className={`inline-flex items-center gap-1 whitespace-nowrap rounded-md px-2 py-1 transition ${
                      engine === "planner"
                        ? "bg-white text-slate-900 shadow-sm"
                        : "text-slate-600 hover:text-slate-900"
                    }`}
                    title="Native direct tool-calling single query (no ADK framework or session memory; offline fallback if no API key)"
                  >
                    <Zap className="h-3.5 w-3.5" />
                    Single Query
                  </button>
                </div>

                {providers.length > 0 && activeProviderEntry && (
                  <div className="flex min-w-0 items-center gap-1.5">
                    <select
                      aria-label="LLM Provider"
                      value={activeProviderEntry.id}
                      onChange={(e) =>
                        handleProviderChange(e.target.value as LlmProviderId)
                      }
                      className="max-w-[135px] truncate rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-xs font-medium text-slate-700 shadow-sm transition hover:border-slate-300 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-100"
                    >
                      {providers.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.label}
                        </option>
                      ))}
                    </select>

                    <select
                      aria-label="LLM Model"
                      value={selectedModel || activeProviderEntry.default_model}
                      onChange={(e) => setSelectedModel(e.target.value)}
                      className="max-w-[185px] truncate rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-xs font-medium text-slate-700 shadow-sm transition hover:border-slate-300 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-100"
                    >
                      {activeProviderEntry.models.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.label}
                        </option>
                      ))}
                    </select>
                  </div>
                )}
              </div>
            )}
          </div>

          <div className="flex shrink-0 items-center gap-1.5 text-xs">
            {health && (
              <>
                <span
                  className="inline-flex items-center gap-1 whitespace-nowrap rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-1 font-medium text-emerald-800"
                  title={`${health.extracted_reports} of ${health.total_reports} reports extracted`}
                >
                  <ShieldCheck className="h-3.5 w-3.5" />
                  {health.extracted_reports}/{health.total_reports}
                </span>
                <button
                  type="button"
                  onClick={() => navigate(route === "/metrics" ? "/" : "/metrics")}
                  className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full border px-2.5 py-1 font-medium transition ${
                    route === "/metrics"
                      ? "border-blue-500 bg-blue-50 text-blue-800"
                      : "border-slate-200 bg-white text-slate-700 hover:border-slate-300 hover:bg-slate-50"
                  }`}
                  title={route === "/metrics" ? "Back to Underwriter View" : "Pipeline Metrics"}
                >
                  <Activity className="h-3.5 w-3.5" />
                  {route === "/metrics" ? "Workspace" : "Metrics"}
                </button>
              </>
            )}
            <a
              href={APP_STORE_URL}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 whitespace-nowrap rounded-full bg-slate-900 px-2.5 py-1 font-medium text-white shadow-sm transition hover:bg-slate-800"
              title="Download Storm Desk on the Apple App Store"
            >
              <Smartphone className="h-3.5 w-3.5" />
              iOS App
            </a>
          </div>
        </div>
      </header>

      {route === "/metrics" ? (
        <MetricsPage onBack={() => navigate("/")} />
      ) : engine === "adk" ? (
        <>
          {/* ChatGPT / Gemini-Style Split Workspace */}
          <main className="mx-auto grid max-w-[1440px] grid-cols-1 gap-4 px-4 py-4 sm:px-6 lg:grid-cols-12">
            {/* Left Pane: Conversational Chat Thread */}
            <div className="lg:col-span-6">
              <ChatWorkspace
                totalReports={health?.total_reports ?? null}
                agentModel={
                  selectedModel ||
                  health?.agent_model ||
                  health?.qa_model ||
                  "gemini-3.1-flash-lite"
                }
                turns={chatTurns}
                activeTurnId={activeTurnId}
                pendingQuestion={pendingQuestion}
                loading={loading}
                error={error}
                selectedReportId={selectedReport?.id ?? null}
                onSend={runAdkChat}
                onNewChat={handleNewChat}
                onSelectTurn={selectTurn}
                onSelectSource={handleSelectSource}
                onSelectReportId={(rid) => openReportById(rid)}
              />
            </div>

            {/* Right Pane: Synchronized Live Evidence (Map + Matching Reports Table) */}
            <div className="flex flex-col gap-3 lg:col-span-6">
              <div className="flex items-center justify-between px-1">
                <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                  Live Evidence Panel{" "}
                  <span className="ml-1 font-normal normal-case text-slate-400">
                    ({reports.length} {reports.length === 1 ? "report" : "reports"})
                  </span>
                </span>
                <div className="inline-flex rounded-lg border border-slate-200 bg-white p-0.5 text-[11px] font-medium">
                  <button
                    type="button"
                    onClick={() => setEvidenceView("split")}
                    className={`inline-flex items-center gap-1 rounded px-2 py-0.5 ${evidenceView === "split"
                        ? "bg-slate-900 text-white"
                        : "text-slate-600 hover:text-slate-900"
                      }`}
                  >
                    <LayoutPanelTop className="h-3 w-3" />
                    Split
                  </button>
                  <button
                    type="button"
                    onClick={() => setEvidenceView("map")}
                    className={`inline-flex items-center gap-1 rounded px-2 py-0.5 ${evidenceView === "map"
                        ? "bg-slate-900 text-white"
                        : "text-slate-600 hover:text-slate-900"
                      }`}
                  >
                    <MapIcon className="h-3 w-3" />
                    Map
                  </button>
                  <button
                    type="button"
                    onClick={() => setEvidenceView("table")}
                    className={`inline-flex items-center gap-1 rounded px-2 py-0.5 ${evidenceView === "table"
                        ? "bg-slate-900 text-white"
                        : "text-slate-600 hover:text-slate-900"
                      }`}
                  >
                    <TableIcon className="h-3 w-3" />
                    Table
                  </button>
                </div>
              </div>

              {(evidenceView === "split" || evidenceView === "map") && (
                <StormMap
                  reports={reports}
                  mapStats={mapStats}
                  selectedReportId={selectedReport?.id ?? null}
                  onSelectReport={handleSelectReport}
                  heightClass={
                    evidenceView === "map"
                      ? "h-[calc(100vh-154px)] min-h-[580px]"
                      : "h-[310px]"
                  }
                />
              )}

              {(evidenceView === "split" || evidenceView === "table") && (
                <ReportsTable
                  reports={reports}
                  selectedReportId={selectedReport?.id ?? null}
                  onSelectReport={handleSelectReport}
                  heightClass={
                    evidenceView === "table"
                      ? "h-[calc(100vh-154px)] min-h-[580px]"
                      : "h-[calc(100vh-476px)] min-h-[300px]"
                  }
                />
              )}
            </div>
          </main>

          <ReportDrawer
            report={selectedReport}
            extraQuotes={highlightedSourceQuotes}
            onClose={() => setSelectedReport(null)}
          />
        </>
      ) : (
            <>
              {/* Classic Single-Turn Fast Planner Mode */}
              <main className="mx-auto max-w-7xl space-y-5 px-4 py-6 sm:px-6">
                <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                  <form
                    onSubmit={handlePlannerSubmit}
                    className="flex flex-col gap-3 sm:flex-row"
                  >
                    <div className="relative flex-1">
                      <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                      <input
                        type="text"
                        value={question}
                        onChange={(e) => setQuestion(e.target.value)}
                        placeholder='Ask a plain-English question (e.g., "How many tornadoes hit Texas?" or "Show me reports with power outages")'
                        className="w-full rounded-lg border border-slate-300 bg-white py-2.5 pl-10 pr-4 text-sm text-slate-900 placeholder:text-slate-400 focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-200"
                      />
                    </div>
                    <div className="flex gap-2">
                      <button
                        type="submit"
                        disabled={loading || !question.trim()}
                        className="inline-flex items-center justify-center gap-2 rounded-lg bg-slate-900 px-5 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        {loading ? (
                          <>
                            <Loader2 className="h-4 w-4 animate-spin" />
                            Thinking…
                          </>
                        ) : (
                          "Ask Storm Desk"
                        )}
                      </button>
                      {answerResponse && (
                        <button
                          type="button"
                          onClick={handlePlannerReset}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
                          title={
                            health
                              ? `Reset to all ${health.total_reports} reports`
                              : "Reset to all reports"
                          }
                        >
                          <RotateCcw className="h-4 w-4" />
                          Reset
                        </button>
                      )}
                    </div>
                  </form>

                  <div className="mt-3 flex flex-wrap items-center gap-2">
                    <span className="text-xs font-medium text-slate-500">
                      Try asking:
                    </span>
                    {SAMPLE_QUESTIONS.map((sample) => (
                      <button
                        key={sample.label}
                        type="button"
                    onClick={() => runFastPlanner(sample.question)}
                    className="rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-xs font-medium text-slate-700 transition hover:border-blue-300 hover:bg-blue-50 hover:text-blue-800"
                  >
                    {sample.label}
                  </button>
                ))}
                  </div>

                  {error && (
                    <div className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs font-medium text-red-800">
                      {error}
                    </div>
                  )}
                </section>

                {answerResponse && (
                  <AnswerCard
                    response={answerResponse}
                    selectedReportId={selectedReport?.id ?? null}
                    onSelectSource={handleSelectSource}
                  />
                )}

                <section className="grid grid-cols-1 gap-5 lg:grid-cols-12">
                  <div className="lg:col-span-7">
                    <ReportsTable
                      reports={reports}
                      selectedReportId={selectedReport?.id ?? null}
                      onSelectReport={handleSelectReport}
                    />
                  </div>
                  <div className="lg:col-span-5">
                    <StormMap
                      reports={reports}
                      mapStats={mapStats}
                      selectedReportId={selectedReport?.id ?? null}
                      onSelectReport={handleSelectReport}
                    />
                  </div>
                </section>
              </main>

              <ReportDrawer
                report={selectedReport}
                extraQuotes={highlightedSourceQuotes}
                onClose={() => setSelectedReport(null)}
              />
            </>
      )}
    </div>
  );
}
