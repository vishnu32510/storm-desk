import { useMemo } from "react";
import { Calendar, CheckCircle2, MapPin, MapPinOff, MinusCircle, Quote, X } from "lucide-react";
import type { StormReport } from "../types";
import { buildHighlightedSegments, formatExactUsd, getEventColor } from "../utils/format";

interface ReportDrawerProps {
  report: StormReport | null;
  extraQuotes?: string[];
  onClose: () => void;
}

interface OrderedField {
  key: string;
  label: string;
  present: boolean;
  value: string;
  quote: string | null;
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

  // Fixed canonical schema order matching records.jsonl — always rendered in this exact order
  const orderedFields: OrderedField[] = [
    {
      key: "event_type",
      label: "Event Type",
      present: report.event_type !== null,
      value: report.event_type ?? "Not stated (null)",
      quote: report.event_type_quote,
    },
    {
      key: "deaths",
      label: "Deaths",
      present: report.deaths !== null,
      value: report.deaths !== null ? String(report.deaths) : "Not stated (null)",
      quote: report.deaths_quote,
    },
    {
      key: "injuries",
      label: "Injuries",
      present: report.injuries !== null,
      value: report.injuries !== null ? String(report.injuries) : "Not stated (null)",
      quote: report.injuries_quote,
    },
    {
      key: "property_damage_usd",
      label: "Property Damage",
      present: report.property_damage_usd !== null,
      value:
        report.property_damage_usd !== null
          ? formatExactUsd(report.property_damage_usd)
          : "Not stated (null)",
      quote: report.property_damage_usd_quote,
    },
    {
      key: "hail_size_in",
      label: "Hail Size",
      present: report.hail_size_in !== null,
      value:
        report.hail_size_in !== null ? `${report.hail_size_in} in` : "Not stated (null)",
      quote: report.hail_size_in_quote,
    },
    {
      key: "wind_speed_mph",
      label: "Wind Speed",
      present: report.wind_speed_mph !== null,
      value:
        report.wind_speed_mph !== null
          ? `${report.wind_speed_mph} mph`
          : "Not stated (null)",
      quote: report.wind_speed_mph_quote,
    },
    {
      key: "tornado_rating",
      label: "Tornado Rating",
      present: report.tornado_rating !== null,
      value: report.tornado_rating ?? "Not stated (null)",
      quote: report.tornado_rating_quote,
    },
  ];

  const filledCount =
    orderedFields.filter((f) => f.present).length + (report.damaged.length > 0 ? 1 : 0);
  const totalFields = orderedFields.length + 1;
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
        {/* Header */}
        <div className="flex items-start justify-between border-b border-slate-200 px-6 py-4">
          <div>
            <div className="flex items-center gap-2">
              <span className="rounded bg-slate-900 px-2 py-0.5 font-mono text-xs font-semibold text-white">
                {report.id}
              </span>
              {report.event_type ? (
                <span
                  className="rounded-full px-2.5 py-0.5 text-xs font-semibold text-white"
                  style={{ backgroundColor: getEventColor(report.event_type) }}
                >
                  {report.event_type}
                  {report.tornado_rating ? ` · ${report.tornado_rating}` : ""}
                </span>
              ) : (
                <span className="rounded-full border border-slate-200 bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-500">
                  Unspecified Event Type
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

        <div className="flex-1 space-y-5 overflow-y-auto p-6">
          {/* 1. One-Line Summary (always present in fixed position) */}
          <div className="rounded-lg border border-blue-100 bg-blue-50/60 p-3.5 text-sm text-slate-800">
            <div className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-blue-700">
              One-Line Summary
            </div>
            {report.summary ?? (
              <span className="italic text-slate-400">Not stated (null)</span>
            )}
          </div>

          {/* 2. Original NOAA Report Text */}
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
                ),
              )}
            </div>
          </div>

          {/* 3. Fixed-Order Structured Fields Table (shows ALL 8 schema fields every time) */}
          <div>
            <div className="mb-2 flex items-center justify-between gap-2">
              <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                Extracted Schema Fields (Fixed Order)
              </h4>
              <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-medium text-slate-600">
                {filledCount} of {totalFields} stated
              </span>
            </div>

            {!report.has_extracted ? (
              <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
                This report has not been extracted into <code>records.jsonl</code> yet.
                Raw text search still works; run extraction to populate structured fields.
              </div>
            ) : (
              <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
                <table className="w-full border-collapse text-left text-xs">
                  <thead className="border-b border-slate-200 bg-slate-50 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                    <tr>
                      <th className="w-[155px] px-3.5 py-2">Field</th>
                      <th className="w-[155px] px-3.5 py-2">Extracted Value</th>
                      <th className="px-3.5 py-2">Verbatim Source Quote</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {orderedFields.map((f) => (
                      <tr
                        key={f.key}
                        className={f.present ? "bg-white" : "bg-slate-50/50"}
                      >
                        <td className="px-3.5 py-2.5 font-medium text-slate-700">
                          <span className="inline-flex items-center gap-1.5">
                            {f.present ? (
                              <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-600" />
                            ) : (
                              <MinusCircle className="h-3.5 w-3.5 shrink-0 text-slate-300" />
                            )}
                            {f.label}
                          </span>
                        </td>
                        <td
                          className={`px-3.5 py-2.5 ${
                            f.present
                              ? "font-semibold text-slate-900"
                              : "text-slate-400"
                          }`}
                        >
                          {f.value}
                        </td>
                        <td className="px-3.5 py-2.5">
                          {f.quote ? (
                            <span className="italic text-slate-600">“{f.quote}”</span>
                          ) : (
                            <span className="text-slate-300">—</span>
                          )}
                        </td>
                      </tr>
                    ))}

                    {/* 8th schema field: Damaged Categories (always shown in the same bottom row) */}
                    <tr
                      className={
                        report.damaged.length > 0 ? "bg-white" : "bg-slate-50/50"
                      }
                    >
                      <td className="align-top px-3.5 py-2.5 font-medium text-slate-700">
                        <span className="inline-flex items-center gap-1.5">
                          {report.damaged.length > 0 ? (
                            <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-600" />
                          ) : (
                            <MinusCircle className="h-3.5 w-3.5 shrink-0 text-slate-300" />
                          )}
                          Damaged
                        </span>
                      </td>
                      <td className="align-top px-3.5 py-2.5">
                        {report.damaged.length > 0 ? (
                          <div className="flex flex-wrap gap-1">
                            {report.damaged.map((item, i) => (
                              <span
                                key={`${item.value}-${i}`}
                                className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-semibold capitalize text-slate-800"
                              >
                                {item.value}
                              </span>
                            ))}
                          </div>
                        ) : (
                          <span className="text-slate-400">None stated ([])</span>
                        )}
                      </td>
                      <td className="align-top px-3.5 py-2.5">
                        {report.damaged.length > 0 ? (
                          <ul className="space-y-1">
                            {report.damaged.map((item, i) => (
                              <li
                                key={`${item.value}-q-${i}`}
                                className="text-slate-600"
                              >
                                <span className="font-medium capitalize text-slate-700">
                                  {item.value}:
                                </span>{" "}
                                <span className="italic">“{item.quote}”</span>
                              </li>
                            ))}
                          </ul>
                        ) : (
                          <span className="text-slate-300">—</span>
                        )}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      </aside>
    </div>
  );
}
