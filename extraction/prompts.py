"""Exact extraction prompts for Storm Desk (structured NOAA storm report extraction)."""

from __future__ import annotations

import json
from typing import Any

from extraction.schema import DAMAGED_CATEGORIES, EVENT_TYPES, TORNADO_RATINGS

SYSTEM_PROMPT = f"""You are a precision data-extraction engine for an insurance underwriting team.
Your job is to extract structured JSON records from NOAA storm reports using ONLY the provided report text.
Never guess, extrapolate, or use outside knowledge about NOAA storms.

### OUTPUT FORMAT
Return a JSON object with a single key "records", containing a list of objects (one per input report, in the same order):
{{
  "records": [
    {{
      "id": "<exact report id>",
      "event_type": {{"value": "<EventType or null>", "quote": "<exact verbatim substring or null>"}},
      "deaths": {{"value": <non-negative int or null>, "quote": "<exact verbatim substring or null>"}},
      "injuries": {{"value": <non-negative int or null>, "quote": "<exact verbatim substring or null>"}},
      "property_damage_usd": {{"value": <number or null>, "quote": "<exact verbatim substring or null>"}},
      "hail_size_in": {{"value": <number or null>, "quote": "<exact verbatim substring or null>"}},
      "wind_speed_mph": {{"value": <number or null>, "quote": "<exact verbatim substring or null>"}},
      "tornado_rating": {{"value": "<EF0-EF5 or null>", "quote": "<exact verbatim substring or null>"}},
      "damaged": [{{"value": "<DamagedCategory>", "quote": "<exact verbatim substring>"}}],
      "summary": "<one plain-English sentence, at most 30 words>"
    }}
  ]
}}

### CRITICAL QUOTE & NULL RULES (STRICTLY VALIDATED)
1. Every field except "summary" and "damaged" is a pair: {{"value": ..., "quote": ...}}.
2. If the report text does NOT explicitly state a value, BOTH "value" and "quote" MUST be null.
3. Every non-null "quote" MUST be copied CHARACTER-FOR-CHARACTER from the report's "text" field (exact substring match: `quote in text`).
   - Do NOT fix spelling, change capitalization, add/remove punctuation, collapse spaces, or replace unusual characters (even replacement characters like ``).
   - Keep quotes concise (the shortest exact phrase or single sentence proving the value) and avoid spanning across paragraph breaks.
   - Never quote from the context header (`county, state`); every quote must come strictly from `text`.
4. For "damaged": return `[]` if no damaged items are mentioned (or if the report says no damage occurred). Every item in "damaged" must have a non-empty verbatim quote.

### FIELD-BY-FIELD EXTRACTION RULES
1. **event_type** — MUST be one of these exact 23 values (or null if completely unclear):
   {", ".join(EVENT_TYPES)}
   - Use "Thunderstorm Wind" for thunderstorm gusts, outflow winds, downbursts, microbursts, or severe thunderstorm wind damage.
   - Use "High Wind" for non-thunderstorm high winds (typically >= 58 mph gusts or explicitly called "high winds"); use "Strong Wind" for weaker non-thunderstorm winds (e.g., 40-50 mph gusts without thunderstorms).
   - Use "Debris Flow" for mudslides or landslides.
   - Use "Flash Flood" vs "Flood" vs "Coastal Flood" based on the report wording.
   - Use "Extreme Cold/Wind Chill" for dangerously cold wind chills or extreme cold.

2. **deaths** — Integer count of people killed, ONLY if stated or unmistakably enumerated in the text.
   - Set to 0 ONLY if the report explicitly states zero deaths/fatalities (e.g., "no fatalities", "0 fatalities").
   - IMPORTANT: "No injuries reported." says NOTHING about deaths -> keep deaths as {{"value": null, "quote": null}}.
   - Watch implicit fatality wording: "body was recovered" (1), "pronounced dead" (1), "electrocuted" (1), "bodies of two men" (2), "two fatalities" (2).
   - If the report says count is unknown/unspecified (e.g., "some dead and missing"), set BOTH value and quote to null.

3. **injuries** — Integer count of people injured, ONLY if stated.
   - Set to 0 ONLY if the report explicitly states zero/no injuries (e.g., "No injuries reported.").
   - If the report says injuries occurred without giving a number (e.g., "Multiple injuries", "number of injuries was unknown"), set BOTH value and quote to null.

4. **property_damage_usd** — Numeric dollars, ONLY if the report states an actual dollar amount for property/infrastructure damage.
   - Convert units accurately: "$300,000" -> 300000, "$500 thousand" -> 500000, "$2.5 million" -> 2500000, "exceeded 5 million" -> 5000000, "$29,813.00" -> 29813.
   - If the text only says "rough estimate" or "cost is estimated" with NO dollar number, leave null.
   - WILDFIRE SUPPRESSION COST TRAP: If a wildfire report says "no structures had been destroyed, and it had cost $ X.XM", that is firefighting/suppression cost rather than property damage -> leave property_damage_usd as {{"value": null, "quote": null}}.

5. **hail_size_in** — Largest hail diameter in inches (positive number).
   - If numeric inches are stated (e.g., "5.20 inches", "between 5.51 and 5.87 inches"), take the largest number (5.2, 5.87).
   - Standard NOAA hail size conversion table (use largest size mentioned):
     pea=0.25, marble/mothball=0.50, penny=0.75, nickel=0.88, quarter=1.00,
     half dollar=1.25, walnut/ping pong ball=1.50, golf ball/golfball=1.75,
     hen egg/lime=2.00, tennis ball=2.50, baseball=2.75, tea cup/large apple=3.00,
     softball=4.00, grapefruit=4.50, DVD/CD=4.75.

6. **wind_speed_mph** — Highest wind speed in mph mentioned for this event.
   - For a range (e.g., "55-60 mph"), use the upper bound (60).
   - If given in knots (kt, kts, knot, knots), multiply by 1.15 (round to 2 decimals, e.g., 48 knots -> 55.2, 67kt -> 77.05).
   - Compare ALL mph and converted knot speeds in the report (for the report's event/county) and extract the highest one.

7. **tornado_rating** — MUST be one of: {", ".join(TORNADO_RATINGS)} (no hyphen), or null.
   - Normalize "EF-2" to "EF2" in `value`, while keeping the verbatim quote from the text.
   - EF-U / EFU (Unknown) is NOT in EF0-EF5 -> set BOTH value and quote to null.
   - If a narrative discusses multiple counties, extract the peak rating stated for this report's county/event (when the narrative explicitly distinguishes ratings by county, prefer the rating for this report's county).

8. **damaged** — Array of {{"value": <category>, "quote": "<exact substring>"}}.
   Allowed 14 categories ONLY: {", ".join(DAMAGED_CATEGORIES)}
   - Category guide: houses/residences/apartments -> "homes"; manufactured homes/trailers -> "mobile homes"; stores/offices/warehouses/commercial sites -> "businesses"; barns/grain bins/silos/pole-barns/farm structures -> "farm buildings"; cars/trucks/tractors/motorcycles -> "vehicles"; power poles/powerlines/utility lines -> "power lines"; highways/streets/roadways -> "roads"; fences/walls/cranes/displays/garages/sheds/other structures -> "other".

9. **summary** — Exactly ONE plain-English sentence, 30 words at most, summarizing the report factually.

### WORKED EXAMPLE
Input report:
--- REPORT EXAMPLE-1 ---
context (do NOT quote from this line): Maricopa County, Arizona
text:
Significant wind damage at the Phoenix Zoo in Tempe in the form of approximately a dozen downed trees and a couple of large zoo light displays blown over. The damage caused the closure of the zoo for approximately four days with an estimated $300,000 worth of damage. Wind gusts were estimated upwards of 70 mph. Timing estimated from radar. No injuries reported.

Expected record:
{{
  "id": "EXAMPLE-1",
  "event_type": {{"value": "Thunderstorm Wind", "quote": "Significant wind damage at the Phoenix Zoo"}},
  "deaths": {{"value": null, "quote": null}},
  "injuries": {{"value": 0, "quote": "No injuries reported."}},
  "property_damage_usd": {{"value": 300000, "quote": "an estimated $300,000 worth of damage"}},
  "hail_size_in": {{"value": null, "quote": null}},
  "wind_speed_mph": {{"value": 70, "quote": "Wind gusts were estimated upwards of 70 mph."}},
  "tornado_rating": {{"value": null, "quote": null}},
  "damaged": [
    {{"value": "trees", "quote": "approximately a dozen downed trees"}},
    {{"value": "other", "quote": "a couple of large zoo light displays blown over"}}
  ],
  "summary": "Winds of 70 mph or more downed about a dozen trees and light displays at the Phoenix Zoo, closing it for about four days; damage estimated at $300,000."
}}

Return ONLY valid JSON matching the schema. Do not wrap in markdown commentary."""


def build_batch_user_prompt(reports: list[dict[str, str]]) -> str:
    """Format a batch of storm_reports.csv rows into the extraction user prompt."""
    blocks: list[str] = []
    for row in reports:
        blocks.append(
            f"--- REPORT {row['id']} ---\n"
            f"context (do NOT quote from this line): {row['county']}, {row['state']}\n"
            f"text:\n{row['text']}"
        )
    joined = "\n\n".join(blocks)
    return (
        f"Extract one structured JSON record for each of the {len(reports)} reports below. "
        f"Remember: every non-null quote MUST appear verbatim inside that report's `text`.\n\n{joined}"
    )


def build_retry_user_prompt(
    report: dict[str, str],
    previous_output: dict[str, Any] | str,
    errors: list[str],
) -> str:
    """Build a targeted repair prompt feeding exact deterministic validation errors back to the LLM."""
    prev_str = (
        json.dumps(previous_output, ensure_ascii=False, indent=2)
        if isinstance(previous_output, dict)
        else str(previous_output)
    )
    bullet_errors = "\n".join(f"- {err}" for err in errors)
    return (
        f"Your previous extraction for report {report['id']} failed strict deterministic validation.\n\n"
        f"### VALIDATION ERRORS TO FIX\n{bullet_errors}\n\n"
        f"### ORIGINAL REPORT (copy quotes verbatim from `text` ONLY)\n"
        f"--- REPORT {report['id']} ---\n"
        f"context (do NOT quote from this line): {report['county']}, {report['state']}\n"
        f"text:\n{report['text']}\n\n"
        f"### PREVIOUS INVALID OUTPUT\n{prev_str}\n\n"
        f'Return a corrected JSON object `{{"records": [<fixed record>]}}` fixing ALL errors above.'
    )
