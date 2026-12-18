import { useEffect, useMemo, useState } from "react";
import { ArrowDown, ArrowUp, ArrowUpDown, MapPin, MapPinOff } from "lucide-react";
import type { StormReport } from "../types";
import { formatUsd, getEventColor } from "../utils/format";

interface ReportsTableProps {
  reports: StormReport[];
  selectedReportId: string | null;
  onSelectReport: (report: StormReport) => void;
  heightClass?: string;
}

type SortKey =
  | "id"
  | "date"
  | "state"
  | "event_type"
  | "property_damage_usd"
  | "wind_speed_mph"
  | "hail_size_in"
  | "deaths"
  | "injuries";

export function ReportsTable({
  reports,
  selectedReportId,
  onSelectReport,
  heightClass = "h-[520px]",
}: ReportsTableProps) {
  // null preserves backend relevance/metric rank order until the user clicks a column header
  const [sortKey, setSortKey] = useState<SortKey | null>(null);
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");

  useEffect(() => {
    setSortKey(null);
  }, [reports]);

  const toggleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDir((prev) => (prev === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(key);
      setSortDir(
        key === "property_damage_usd" ||
          key === "wind_speed_mph" ||
          key === "hail_size_in" ||
          key === "deaths" ||
          key === "injuries" ||
          key === "date"
          ? "desc"
          : "asc"
      );
    }
  };

  const sorted = useMemo(() => {
    if (!sortKey) return reports;
    const copy = [...reports];
    copy.sort((a, b) => {
      const av = a[sortKey];
      const bv = b[sortKey];
      if (av == null && bv == null) return a.id.localeCompare(b.id);
      if (av == null) return 1;
      if (bv == null) return -1;

      let cmp = 0;
      if (typeof av === "number" && typeof bv === "number") {
        cmp = av - bv;
      } else {
        cmp = String(av).localeCompare(String(bv));
      }
      return sortDir === "asc" ? cmp : -cmp;
    });
    return copy;
  }, [reports, sortKey, sortDir]);

  const SortIcon = ({ col }: { col: SortKey }) => {
    if (sortKey !== col) return <ArrowUpDown className="h-3 w-3 opacity-40" />;
    return sortDir === "asc" ? (
      <ArrowUp className="h-3 w-3 text-blue-600" />
    ) : (
      <ArrowDown className="h-3 w-3 text-blue-600" />
    );
  };

  return (
    <div className={`flex ${heightClass} flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm`}>
      <div className="flex items-center justify-between border-b border-slate-200 bg-slate-50 px-4 py-2.5">
        <h2 className="text-sm font-semibold text-slate-800">
          Matching Reports{" "}
          <span className="ml-1 rounded-full bg-slate-200 px-2 py-0.5 text-xs font-medium text-slate-700">
            {reports.length}
          </span>
        </h2>
        <span className="text-xs text-slate-500">
          Click any row to read full report &amp; quotes
        </span>
      </div>

      {reports.length === 0 ? (
        <div className="flex flex-1 items-center justify-center p-8 text-center text-sm text-slate-500">
          No matching storm reports to display.
        </div>
      ) : (
        <div className="flex-1 overflow-auto">
          <table className="w-full border-collapse text-left text-xs">
            <thead className="sticky top-0 z-10 bg-slate-50 text-[11px] font-semibold uppercase tracking-wider text-slate-500 shadow-[inset_0_-1px_0_0_#e2e8f0]">
              <tr>
                <th className="px-3 py-2.5">
                  <button
                    type="button"
                    onClick={() => toggleSort("id")}
                    className="inline-flex items-center gap-1 hover:text-slate-800"
                  >
                    ID <SortIcon col="id" />
                  </button>
                </th>
                <th className="px-3 py-2.5">
                  <button
                    type="button"
                    onClick={() => toggleSort("date")}
                    className="inline-flex items-center gap-1 hover:text-slate-800"
                  >
                    Date <SortIcon col="date" />
                  </button>
                </th>
                <th className="px-3 py-2.5">
                  <button
                    type="button"
                    onClick={() => toggleSort("state")}
                    className="inline-flex items-center gap-1 hover:text-slate-800"
                  >
                    Location <SortIcon col="state" />
                  </button>
                </th>
                <th className="px-3 py-2.5">
                  <button
                    type="button"
                    onClick={() => toggleSort("event_type")}
                    className="inline-flex items-center gap-1 hover:text-slate-800"
                  >
                    Event <SortIcon col="event_type" />
                  </button>
                </th>
                <th className="px-3 py-2.5 text-right">
                  <button
                    type="button"
                    onClick={() => toggleSort("property_damage_usd")}
                    className="inline-flex items-center gap-1 hover:text-slate-800"
                  >
                    Damage <SortIcon col="property_damage_usd" />
                  </button>
                </th>
                <th className="px-3 py-2.5 text-right">
                  <button
                    type="button"
                    onClick={() => toggleSort("wind_speed_mph")}
                    className="inline-flex items-center gap-1 hover:text-slate-800"
                  >
                    Wind <SortIcon col="wind_speed_mph" />
                  </button>
                </th>
                <th className="px-3 py-2.5 text-right">
                  <button
                    type="button"
                    onClick={() => toggleSort("hail_size_in")}
                    className="inline-flex items-center gap-1 hover:text-slate-800"
                  >
                    Hail <SortIcon col="hail_size_in" />
                  </button>
                </th>
                <th className="px-3 py-2.5 text-center">
                  <button
                    type="button"
                    onClick={() => toggleSort("deaths")}
                    className="inline-flex items-center gap-1 hover:text-slate-800"
                  >
                    Deaths <SortIcon col="deaths" />
                  </button>
                </th>
                <th className="px-3 py-2.5 text-center">
                  <button
                    type="button"
                    onClick={() => toggleSort("injuries")}
                    className="inline-flex items-center gap-1 hover:text-slate-800"
                  >
                    Injuries <SortIcon col="injuries" />
                  </button>
                </th>
                <th className="px-2 py-2.5 text-center">Map</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {sorted.map((rep) => {
                const isSelected = selectedReportId === rep.id;
                const hasCoords = rep.lat !== null && rep.lon !== null;
                const color = getEventColor(rep.event_type);

                return (
                  <tr
                    key={rep.id}
                    onClick={() => onSelectReport(rep)}
                    className={`cursor-pointer transition-colors ${
                      isSelected
                        ? "bg-blue-50/90 hover:bg-blue-100/70"
                        : "hover:bg-slate-50"
                    }`}
                  >
                    <td className="whitespace-nowrap px-3 py-2.5 font-mono font-semibold text-slate-800">
                      {rep.id}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-slate-600">
                      {rep.date}
                    </td>
                    <td className="max-w-[160px] truncate px-3 py-2.5 text-slate-800">
                      <span className="font-medium">{rep.county}</span>,{" "}
                      <span className="text-slate-500">{rep.state}</span>
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5">
                      {rep.event_type ? (
                        <span className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-2 py-0.5 font-medium text-slate-800">
                          <span
                            className="h-2 w-2 rounded-full"
                            style={{ backgroundColor: color }}
                          />
                          {rep.event_type}
                          {rep.tornado_rating ? ` (${rep.tornado_rating})` : ""}
                        </span>
                      ) : (
                        <span className="text-slate-400">
                          {rep.has_extracted ? "Unspecified" : "Not extracted"}
                        </span>
                      )}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right font-medium text-slate-800">
                      {formatUsd(rep.property_damage_usd)}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right text-slate-600">
                      {rep.wind_speed_mph !== null ? `${rep.wind_speed_mph} mph` : "—"}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right text-slate-600">
                      {rep.hail_size_in !== null ? `${rep.hail_size_in}"` : "—"}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-center text-slate-600">
                      {rep.deaths ?? "—"}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-center text-slate-600">
                      {rep.injuries ?? "—"}
                    </td>
                    <td className="px-2 py-2.5 text-center">
                      {hasCoords ? (
                        <MapPin
                          className="mx-auto h-3.5 w-3.5 text-emerald-600"
                          aria-label="Has coordinates"
                        />
                      ) : (
                        <MapPinOff
                          className="mx-auto h-3.5 w-3.5 text-slate-300"
                          aria-label="No coordinates"
                        />
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
