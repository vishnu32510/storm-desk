import { useMemo } from "react";
import { Calendar, MapPin, MapPinOff, Quote, X } from "lucide-react";
import type { StormReport } from "../types";
import { buildHighlightedSegments, formatExactUsd, getEventColor } from "../utils/format";

interface ReportDrawerProps {
  report: StormReport | null;
  extraQuotes?: string[];
  onClose: () => void;
}

export function ReportDrawer({ report, extraQuotes = [], onClose }: ReportDrawerProps) {
  const allQuotes = useMemo(() => {
    if (!report) return [];
    const qs: string[] = [...extraQuotes, ...report.matched_quotes];
    const fieldQuotes = [
      report.event_type_quote,
      report.deaths_quote,
      report.injuries_quote,
      report.property_damage_usd_quote,
      report.hail_size_in_quote,
      report.wind_speed_mph_quote,
      report.tornado_rating_quote,
      ...report.damaged.map((d) => d.quote),
    ];
    for (const q of fieldQuotes) {
      if (q) qs.push(q);
    }
    return qs;
  }, [report, extraQuotes]);

  const segments = useMemo(() => {
    if (!report) return [];
    return buildHighlightedSegments(report.raw_text, allQuotes);
  }, [report, allQuotes]);

  if (!report) return null;

  const fields: Array<{ label: string; value: string; quote: string | null }> = [
    {
      label: "Event Type",
      value: report.event_type ?? "Not stated (null)",
      quote: report.event_type_quote,
    },
    {
      label: "Property Damage",
      value:
        report.property_damage_usd !== null
          ? formatExactUsd(report.property_damage_usd)
          : "Not stated (null)",
      quote: report.property_damage_usd_quote,
    },
    {
      label: "Peak Wind Speed",
      value:
        report.wind_speed_mph !== null
          ? `${report.wind_speed_mph} mph`
          : "Not stated (null)",
      quote: report.wind_speed_mph_quote,
    },
    {
      label: "Largest Hail",
      value:
        report.hail_size_in !== null
          ? `${report.hail_size_in} in`
          : "Not stated (null)",
      quote: report.hail_size_in_quote,
    },
    {
      label: "Tornado Rating",
      value: report.tornado_rating ?? "Not stated (null)",
      quote: report.tornado_rating_quote,
    },
    {
      label: "Deaths",
      value: report.deaths !== null ? String(report.deaths) : "Not stated (null)",
      quote: report.deaths_quote,
    },
    {
      label: "Injuries",
      value: report.injuries !== null ? String(report.injuries) : "Not stated (null)",
      quote: report.injuries_quote,
    },
  ];

  const hasCoords = report.lat !== null && report.lon !== null;

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-slate-900/40 backdrop-blur-[1px]"
      onClick={onClose}
    >
      <aside
        className="flex h-full w-full max-w-2xl flex-col bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between border-b border-slate-200 px-6 py-4">
          <div>
            <div className="flex items-center gap-2">
              <span className="rounded bg-slate-900 px-2 py-0.5 font-mono text-xs font-semibold text-white">
                {report.id}
              </span>
              {report.event_type && (
                <span
                  className="rounded-full px-2.5 py-0.5 text-xs font-semibold text-white"
                  style={{ backgroundColor: getEventColor(report.event_type) }}
                >
                  {report.event_type}
                  {report.tornado_rating ? ` · ${report.tornado_rating}` : ""}
                </span>
              )}
            </div>
            <h3 className="mt-1.5 text-lg font-semibold text-slate-900">
              {report.county} County, {report.state}
            </h3>
            <div className="mt-1 flex flex-wrap items-center gap-4 text-xs text-slate-500">
              <span className="inline-flex items-center gap-1">
                <Calendar className="h-3.5 w-3.5" />
                {report.date} at {report.time}
              </span>
              {hasCoords ? (
                <span className="inline-flex items-center gap-1 text-emerald-700">
                  <MapPin className="h-3.5 w-3.5" />
                  {report.lat?.toFixed(4)}, {report.lon?.toFixed(4)}
                </span>
              ) : (
                <span className="inline-flex items-center gap-1 text-slate-400">
                  <MapPinOff className="h-3.5 w-3.5" />
                  No coordinates (unmapped)
                </span>
              )}
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            aria-label="Close report drawer"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="flex-1 space-y-6 overflow-y-auto p-6">
          {report.summary && (
            <div className="rounded-lg border border-blue-100 bg-blue-50/60 p-3.5 text-sm text-slate-800">
              <div className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-blue-700">
                One-Line Summary
              </div>
              {report.summary}
            </div>
          )}

          <div>
            <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500">
              <Quote className="h-3.5 w-3.5" />
              Original NOAA Report Text (verbatim quotes highlighted)
            </div>
            <div className="whitespace-pre-wrap rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm leading-relaxed text-slate-800">
              {segments.map((seg, idx) =>
                seg.highlighted ? (
                  <mark
                    key={idx}
                    className="rounded bg-amber-200/90 px-0.5 text-slate-950"
                  >
                    {seg.text}
                  </mark>
                ) : (
                  <span key={idx}>{seg.text}</span>
                )
              )}
            </div>
          </div>

          <div>
            <h4 className="mb-2.5 text-xs font-semibold uppercase tracking-wide text-slate-500">
              Extracted Structured Fields &amp; Supporting Quotes
            </h4>
            {!report.has_extracted ? (
              <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
                This report has not been extracted into <code>records.jsonl</code> yet.
                Raw text search still works; run extraction to populate structured fields.
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                {fields.map((f) => (
                  <div
                    key={f.label}
                    className={`rounded-lg border p-3 ${
                      f.quote
                        ? "border-slate-200 bg-white"
                        : "border-slate-100 bg-slate-50/70"
                    }`}
                  >
                    <div className="text-[11px] font-medium uppercase tracking-wide text-slate-400">
                      {f.label}
                    </div>
                    <div
                      className={`mt-0.5 text-sm font-semibold ${
                        f.quote ? "text-slate-900" : "font-normal text-slate-400"
                      }`}
                    >
                      {f.value}
                    </div>
                    {f.quote && (
                      <div className="mt-1 text-xs italic text-slate-600">
                        “{f.quote}”
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          {report.damaged.length > 0 && (
            <div>
              <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">
                Damaged Categories ({report.damaged.length})
              </h4>
              <div className="space-y-2">
                {report.damaged.map((item, i) => (
                  <div
                    key={`${item.value}-${i}`}
                    className="flex items-start gap-2.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs"
                  >
                    <span className="shrink-0 rounded-full bg-slate-100 px-2.5 py-0.5 font-semibold capitalize text-slate-800">
                      {item.value}
                    </span>
                    <span className="italic text-slate-600">“{item.quote}”</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </aside>
    </div>
  );
}
