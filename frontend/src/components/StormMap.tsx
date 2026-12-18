import { useEffect, useMemo } from "react";
import { CircleMarker, MapContainer, Popup, TileLayer, useMap } from "react-leaflet";
import L from "leaflet";
import { MapPin } from "lucide-react";
import type { MapStats, StormReport } from "../types";
import { formatUsd, getEventColor } from "../utils/format";

interface StormMapProps {
  reports: StormReport[];
  mapStats: MapStats;
  selectedReportId: string | null;
  onSelectReport: (report: StormReport) => void;
  heightClass?: string;
}

const US_CENTER: [number, number] = [39.5, -98.35];

function MapViewportController({
  mappedReports,
  selectedReport,
}: {
  mappedReports: StormReport[];
  selectedReport: StormReport | null;
}) {
  const map = useMap();

  useEffect(() => {
    if (selectedReport && selectedReport.lat !== null && selectedReport.lon !== null) {
      map.flyTo([selectedReport.lat, selectedReport.lon], Math.max(map.getZoom(), 7), {
        duration: 0.5,
      });
      return;
    }
    if (mappedReports.length === 0) {
      map.setView(US_CENTER, 4);
      return;
    }
    if (mappedReports.length === 1) {
      const only = mappedReports[0];
      map.setView([only.lat!, only.lon!], 7);
      return;
    }
    const bounds = L.latLngBounds(
      mappedReports.map((r) => [r.lat!, r.lon!] as [number, number])
    );
    map.fitBounds(bounds, { padding: [36, 36], maxZoom: 8 });
  }, [map, mappedReports, selectedReport]);

  return null;
}

export function StormMap({
  reports,
  mapStats,
  selectedReportId,
  onSelectReport,
  heightClass = "h-[520px]",
}: StormMapProps) {
  // Strictly exclude reports without valid coordinates so no pin is ever plotted at (0, 0)
  const mappedReports = useMemo(
    () =>
      reports.filter(
        (r) =>
          r.lat !== null &&
          r.lon !== null &&
          Number.isFinite(r.lat) &&
          Number.isFinite(r.lon)
      ),
    [reports]
  );

  const selectedReport = useMemo(
    () => mappedReports.find((r) => r.id === selectedReportId) ?? null,
    [mappedReports, selectedReportId]
  );

  return (
    <div className={`flex ${heightClass} flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm`}>
      <div className="flex items-center justify-between border-b border-slate-200 bg-slate-50 px-4 py-2.5">
        <div className="flex items-center gap-1.5">
          <MapPin className="h-4 w-4 text-blue-600" />
          <h2 className="text-sm font-semibold text-slate-800">Storm Map</h2>
        </div>
        <span className="text-xs text-slate-600">
          Showing{" "}
          <strong className="font-semibold text-slate-900">
            {mapStats.mapped_count}
          </strong>{" "}
          of{" "}
          <strong className="font-semibold text-slate-900">
            {mapStats.total_matching}
          </strong>{" "}
          matching reports
          {mapStats.unmapped_count > 0 && (
            <span className="text-slate-500">
              {" "}
              ({mapStats.unmapped_count} have no coordinates)
            </span>
          )}
        </span>
      </div>

      <div className="relative flex-1">
        <MapContainer
          center={US_CENTER}
          zoom={4}
          scrollWheelZoom={true}
          className="h-full w-full"
        >
          <TileLayer
            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          />
          <MapViewportController
            mappedReports={mappedReports}
            selectedReport={selectedReport}
          />
          {mappedReports.map((rep) => {
            const isSelected = rep.id === selectedReportId;
            const color = getEventColor(rep.event_type);
            return (
              <CircleMarker
                key={rep.id}
                center={[rep.lat!, rep.lon!]}
                radius={isSelected ? 10 : 6}
                pathOptions={{
                  color: isSelected ? "#1d4ed8" : "#ffffff",
                  weight: isSelected ? 3 : 1.5,
                  fillColor: color,
                  fillOpacity: isSelected ? 0.95 : 0.8,
                }}
                eventHandlers={{
                  click: () => onSelectReport(rep),
                }}
              >
                <Popup>
                  <div className="min-w-[200px] text-xs">
                    <div className="flex items-center justify-between gap-2 font-semibold text-slate-900">
                      <span className="font-mono">{rep.id}</span>
                      <span>{rep.date}</span>
                    </div>
                    <div className="mt-0.5 text-slate-600">
                      {rep.county}, {rep.state}
                    </div>
                    <div className="mt-1.5 grid grid-cols-2 gap-x-3 gap-y-0.5 border-y border-slate-100 py-1.5 text-[11px]">
                      <span className="text-slate-400">Event</span>
                      <span className="font-medium text-slate-800">
                        {rep.event_type ?? "Unspecified"}
                        {rep.tornado_rating ? ` (${rep.tornado_rating})` : ""}
                      </span>
                      <span className="text-slate-400">Damage</span>
                      <span className="text-slate-800">
                        {rep.property_damage_usd !== null
                          ? formatUsd(rep.property_damage_usd)
                          : "—"}
                      </span>
                      <span className="text-slate-400">Wind / Hail</span>
                      <span className="text-slate-800">
                        {rep.wind_speed_mph !== null ? `${rep.wind_speed_mph} mph` : "—"} /{" "}
                        {rep.hail_size_in !== null ? `${rep.hail_size_in}"` : "—"}
                      </span>
                      <span className="text-slate-400">Deaths / Inj.</span>
                      <span className="text-slate-800">
                        {rep.deaths ?? "—"} / {rep.injuries ?? "—"}
                      </span>
                    </div>
                    <p className="mt-1.5 line-clamp-3 text-slate-700">
                      {rep.summary ?? rep.raw_text}
                    </p>
                    <button
                      type="button"
                      onClick={() => onSelectReport(rep)}
                      className="mt-2 font-semibold text-blue-600 hover:underline"
                    >
                      Open full report &amp; quotes →
                    </button>
                  </div>
                </Popup>
              </CircleMarker>
            );
          })}
        </MapContainer>
      </div>

      <div className="flex flex-wrap items-center gap-3 border-t border-slate-100 bg-slate-50 px-4 py-2 text-[11px] text-slate-600">
        {[
          ["Tornado", "#dc2626"],
          ["Hail", "#7c3aed"],
          ["Flood / Rain", "#2563eb"],
          ["Wind", "#d97706"],
          ["Wildfire / Heat", "#ea580c"],
          ["Winter / Ice", "#0891b2"],
        ].map(([label, hex]) => (
          <span key={label} className="inline-flex items-center gap-1">
            <span
              className="h-2.5 w-2.5 rounded-full"
              style={{ backgroundColor: hex }}
            />
            {label}
          </span>
        ))}
      </div>
    </div>
  );
}
