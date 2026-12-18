import { FormEvent, useEffect, useState } from "react";
import { Activity, CloudLightning, Loader2, RotateCcw, Search, ShieldCheck } from "lucide-react";
import { AnswerCard } from "./components/AnswerCard";
import { MetricsPage } from "./components/MetricsPage";
import { ReportDrawer } from "./components/ReportDrawer";
import { ReportsTable } from "./components/ReportsTable";
import { StormMap } from "./components/StormMap";
import type {
  AskResponse,
  HealthResponse,
  MapStats,
  SourceCitation,
  StormReport,
} from "./types";

const SAMPLE_QUESTIONS: Array<{ label: string; question: string }> = [
  {
    label: "Total & Highest Damage",
    question: "What is the total reported property damage in Texas and which storm had the highest?",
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

export default function App() {
  const [route, setRoute] = useState<string>(() => window.location.pathname);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [question, setQuestion] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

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

  const [answerResponse, setAnswerResponse] = useState<AskResponse | null>(null);
  const [reports, setReports] = useState<StormReport[]>([]);
  const [mapStats, setMapStats] = useState<MapStats>({
    total_matching: 0,
    mapped_count: 0,
    unmapped_count: 0,
  });

  const [selectedReport, setSelectedReport] = useState<StormReport | null>(null);
  const [highlightedSourceQuotes, setHighlightedSourceQuotes] = useState<string[]>([]);

  const loadAllReports = async () => {
    try {
      const [hRes, rRes] = await Promise.all([
        fetch("/api/health"),
        fetch("/api/reports?limit=500"),
      ]);
      if (hRes.ok) {
        setHealth(await hRes.json());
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

  useEffect(() => {
    loadAllReports();
  }, []);

  const runQuestion = async (q: string) => {
    const trimmed = q.trim();
    if (!trimmed) return;
    setQuestion(trimmed);
    setLoading(true);
    setError(null);
    setSelectedReport(null);
    setHighlightedSourceQuotes([]);

    try {
      const res = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: trimmed }),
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

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    runQuestion(question);
  };

  const handleReset = () => {
    setQuestion("");
    setAnswerResponse(null);
    setSelectedReport(null);
    setHighlightedSourceQuotes([]);
    setError(null);
    loadAllReports();
  };

  const handleSelectSource = async (citation: SourceCitation) => {
    setHighlightedSourceQuotes([citation.quote]);
    const inList = reports.find((r) => r.id === citation.report_id);
    if (inList) {
      setSelectedReport(inList);
      return;
    }
    try {
      const res = await fetch(`/api/reports/${encodeURIComponent(citation.report_id)}`);
      if (res.ok) {
        setSelectedReport(await res.json());
      }
    } catch {
      // ignore
    }
  };

  const handleSelectReport = (rep: StormReport) => {
    setHighlightedSourceQuotes(rep.matched_quotes ?? []);
    setSelectedReport(rep);
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      {/* Top Header */}
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3.5 sm:px-6">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-slate-900 text-white shadow-sm">
              <CloudLightning className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-lg font-bold tracking-tight text-slate-900">
                Storm Desk
              </h1>
              <p className="text-xs text-slate-500">
                Source-grounded underwriting intelligence over{" "}
                {health ? `${health.total_reports} ` : ""}NOAA US storm reports
              </p>
            </div>
          </div>

          {health && (
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 font-medium text-emerald-800">
                <ShieldCheck className="h-3.5 w-3.5" />
                {health.extracted_reports} / {health.total_reports} extracted
              </span>
              <span className="rounded-full border border-slate-200 bg-slate-100 px-3 py-1 font-medium text-slate-700">
                Q&amp;A Model: {health.qa_model}
              </span>
              <button
                type="button"
                onClick={() => navigate(route === "/metrics" ? "/" : "/metrics")}
                className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 font-medium transition ${
                  route === "/metrics"
                    ? "border-blue-500 bg-blue-50 text-blue-800"
                    : "border-slate-200 bg-white text-slate-700 hover:border-slate-300 hover:bg-slate-50"
                }`}
              >
                <Activity className="h-3.5 w-3.5" />
                {route === "/metrics" ? "Underwriter View" : "Pipeline Metrics"}
              </button>
            </div>
          )}
        </div>
      </header>

      {route === "/metrics" ? (
        <MetricsPage onBack={() => navigate("/")} />
      ) : (
      <>
      <main className="mx-auto max-w-7xl space-y-5 px-4 py-6 sm:px-6">
        {/* Question Box + Sample Prompts */}
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <form onSubmit={handleSubmit} className="flex flex-col gap-3 sm:flex-row">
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
                  onClick={handleReset}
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
            <span className="text-xs font-medium text-slate-500">Try asking:</span>
            {SAMPLE_QUESTIONS.map((sample) => (
              <button
                key={sample.label}
                type="button"
                onClick={() => runQuestion(sample.question)}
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

        {/* Sourced Answer Card */}
        {answerResponse && (
          <AnswerCard
            response={answerResponse}
            selectedReportId={selectedReport?.id ?? null}
            onSelectSource={handleSelectSource}
          />
        )}

        {/* Split View: Sortable Table (left) + Leaflet Map (right) */}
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

      {/* Slide-Over Report Inspector with Highlighted Verbatim Quotes */}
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
