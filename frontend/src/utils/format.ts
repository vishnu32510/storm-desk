export function formatUsd(val: number | null | undefined): string {
  if (val === null || val === undefined) return "—";
  if (val >= 1_000_000) {
    const m = val / 1_000_000;
    return `$${Number.isInteger(m) ? m.toFixed(0) : m.toFixed(2)}M`;
  }
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: val % 1 === 0 ? 0 : 2,
  }).format(val);
}

export function formatExactUsd(val: number | null | undefined): string {
  if (val === null || val === undefined) return "—";
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: val % 1 === 0 ? 0 : 2,
  }).format(val);
}

export function getEventColor(eventType: string | null): string {
  if (!eventType) return "#64748b"; // slate
  const t = eventType.toLowerCase();
  if (t.includes("tornado")) return "#dc2626"; // red
  if (t.includes("hail")) return "#7c3aed"; // violet
  if (t.includes("flood") || t.includes("rain")) return "#2563eb"; // blue
  if (t.includes("wildfire") || t.includes("heat") || t.includes("drought")) return "#ea580c"; // orange
  if (t.includes("wind") || t.includes("dust")) return "#d97706"; // amber
  if (t.includes("snow") || t.includes("winter") || t.includes("ice") || t.includes("blizzard") || t.includes("cold")) {
    return "#0891b2"; // cyan
  }
  return "#475569";
}

export interface TextSegment {
  text: string;
  highlighted: boolean;
}

/**
 * Splits `rawText` into highlighted and plain segments using exact verbatim matches
 * for every non-empty quote in `quotes`. Overlapping intervals are merged cleanly.
 */
export function buildHighlightedSegments(rawText: string, quotes: string[]): TextSegment[] {
  const validQuotes = Array.from(new Set(quotes.filter((q) => q && q.trim().length > 0)));
  if (validQuotes.length === 0) {
    return [{ text: rawText, highlighted: false }];
  }

  const intervals: Array<[number, number]> = [];
  for (const q of validQuotes) {
    let startIdx = 0;
    while (startIdx < rawText.length) {
      const idx = rawText.indexOf(q, startIdx);
      if (idx === -1) break;
      intervals.push([idx, idx + q.length]);
      startIdx = idx + q.length;
    }
  }

  if (intervals.length === 0) {
    return [{ text: rawText, highlighted: false }];
  }

  intervals.sort((a, b) => a[0] - b[0] || b[1] - a[1]);
  const merged: Array<[number, number]> = [intervals[0]];
  for (let i = 1; i < intervals.length; i++) {
    const [curStart, curEnd] = intervals[i];
    const last = merged[merged.length - 1];
    if (curStart <= last[1]) {
      last[1] = Math.max(last[1], curEnd);
    } else {
      merged.push([curStart, curEnd]);
    }
  }

  const segments: TextSegment[] = [];
  let cursor = 0;
  for (const [start, end] of merged) {
    if (start > cursor) {
      segments.push({ text: rawText.slice(cursor, start), highlighted: false });
    }
    segments.push({ text: rawText.slice(start, end), highlighted: true });
    cursor = end;
  }
  if (cursor < rawText.length) {
    segments.push({ text: rawText.slice(cursor), highlighted: false });
  }
  return segments;
}
