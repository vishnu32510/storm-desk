"""Structured query planner for Storm Desk Q&A.

Translates plain-English underwriter questions into a strict Pydantic `QueryPlan`
using either a configured free-tier LLM (`gemini`, `groq`, or `ollama`) or a
deterministic zero-key heuristic fallback. The planner NEVER performs arithmetic
or generates raw SQL—it only selects safe structured operations and filters.
"""

from __future__ import annotations

import os
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from extraction.extract import LLMClient
from extraction.schema import DAMAGED_CATEGORIES, EVENT_TYPES, TORNADO_RATINGS

US_STATES: dict[str, str] = {
    "alabama": "Alabama", "al": "Alabama",
    "alaska": "Alaska", "ak": "Alaska",
    "arizona": "Arizona", "az": "Arizona",
    "arkansas": "Arkansas", "ar": "Arkansas",
    "california": "California", "ca": "California",
    "colorado": "Colorado", "co": "Colorado",
    "connecticut": "Connecticut", "ct": "Connecticut",
    "delaware": "Delaware", "de": "Delaware",
    "florida": "Florida", "fl": "Florida",
    "georgia": "Georgia", "ga": "Georgia",
    "hawaii": "Hawaii", "hi": "Hawaii",
    "idaho": "Idaho", "id": "Idaho",
    "illinois": "Illinois", "il": "Illinois",
    "indiana": "Indiana", "in": "Indiana",
    "iowa": "Iowa", "ia": "Iowa",
    "kansas": "Kansas", "ks": "Kansas",
    "kentucky": "Kentucky", "ky": "Kentucky",
    "louisiana": "Louisiana", "la": "Louisiana",
    "maine": "Maine", "me": "Maine",
    "maryland": "Maryland", "md": "Maryland",
    "massachusetts": "Massachusetts", "ma": "Massachusetts",
    "michigan": "Michigan", "mi": "Michigan",
    "minnesota": "Minnesota", "mn": "Minnesota",
    "mississippi": "Mississippi", "ms": "Mississippi",
    "missouri": "Missouri", "mo": "Missouri",
    "montana": "Montana", "mt": "Montana",
    "nebraska": "Nebraska", "ne": "Nebraska",
    "nevada": "Nevada", "nv": "Nevada",
    "new hampshire": "New Hampshire", "nh": "New Hampshire",
    "new jersey": "New Jersey", "nj": "New Jersey",
    "new mexico": "New Mexico", "nm": "New Mexico",
    "new york": "New York", "ny": "New York",
    "north carolina": "North Carolina", "nc": "North Carolina",
    "north dakota": "North Dakota", "nd": "North Dakota",
    "ohio": "Ohio", "oh": "Ohio",
    "oklahoma": "Oklahoma", "ok": "Oklahoma",
    "oregon": "Oregon", "or": "Oregon",
    "pennsylvania": "Pennsylvania", "pa": "Pennsylvania",
    "rhode island": "Rhode Island", "ri": "Rhode Island",
    "south carolina": "South Carolina", "sc": "South Carolina",
    "south dakota": "South Dakota", "sd": "South Dakota",
    "tennessee": "Tennessee", "tn": "Tennessee",
    "texas": "Texas", "tx": "Texas",
    "utah": "Utah", "ut": "Utah",
    "vermont": "Vermont", "vt": "Vermont",
    "virginia": "Virginia", "va": "Virginia",
    "washington": "Washington", "wa": "Washington",
    "west virginia": "West Virginia", "wv": "West Virginia",
    "wisconsin": "Wisconsin", "wi": "Wisconsin",
    "wyoming": "Wyoming", "wy": "Wyoming",
    "district of columbia": "District of Columbia", "dc": "District of Columbia",
}

MONTH_NAME_TO_NUM: dict[str, int] = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}

MetricName = Literal[
    "reports",
    "deaths",
    "injuries",
    "property_damage_usd",
    "hail_size_in",
    "wind_speed_mph",
    "tornado_rating",
]
OperationName = Literal["count", "sum", "max", "min", "avg", "breakdown", "sum_and_max"]
GroupByName = Literal["state", "event_type", "tornado_rating", "damaged"]


class QueryFilters(BaseModel):
    model_config = ConfigDict(extra="ignore")

    state: str | None = None
    county: str | None = None
    event_types: list[str] = Field(default_factory=list)
    event_type_is_null: bool | None = None
    damaged_categories: list[str] = Field(default_factory=list)
    tornado_ratings: list[str] = Field(default_factory=list)
    min_tornado_rating: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    month: int | None = None
    min_wind_mph: float | None = None
    min_hail_in: float | None = None
    min_damage_usd: float | None = None
    has_deaths: bool | None = None
    has_injuries: bool | None = None
    has_damage_usd: bool | None = None
    text_terms: list[str] = Field(default_factory=list)
    text_match_mode: Literal["any", "all"] = "all"

    def uses_extracted_fields(self) -> bool:
        """True if any active filter relies on structured columns from records.jsonl."""
        return bool(
            self.event_types
            or self.event_type_is_null is not None
            or self.damaged_categories
            or self.tornado_ratings
            or self.min_tornado_rating is not None
            or self.min_wind_mph is not None
            or self.min_hail_in is not None
            or self.min_damage_usd is not None
            or self.has_deaths is not None
            or self.has_injuries is not None
            or self.has_damage_usd is not None
        )


class QueryPlan(BaseModel):
    model_config = ConfigDict(extra="ignore")

    mode: Literal["analytical", "retrieval", "unanswerable"]
    operation: OperationName | None = None
    metric: MetricName | None = None
    group_by: GroupByName | None = None
    top_n: int = 10
    filters: QueryFilters = Field(default_factory=QueryFilters)
    unanswerable_reason: str | None = None

    def uses_extracted_fields(self) -> bool:
        """True if executing this plan requires structured fields from records.jsonl."""
        return (
            self.filters.uses_extracted_fields()
            or self.metric not in (None, "reports")
            or self.group_by in ("event_type", "tornado_rating", "damaged")
        )


_UNANSWERABLE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"\b(insurance\s+(?:carrier|company|companies|provider|payout|claim|claims|policy|policies)|"
            r"policy\s+(?:number|holder|limit|deductible)|claim\s+(?:payout|amount|status|claims?)|"
            r"paid\s+the\s+most\s+claims|premium|deductible|underwriter\s+name|reinsurer|loss\s+ratio)\b",
            re.IGNORECASE,
        ),
        "The storm reports dataset contains NOAA weather narratives and extracted storm impact fields, "
        "not insurance carriers, policy details, deductibles, or claim payout amounts.",
    ),
    (
        re.compile(
            r"\b(forecast|next\s+week|tomorrow|predict|will\s+it\s+(?:rain|snow|storm)|2026|2027|2028)\b",
            re.IGNORECASE,
        ),
        "The dataset only contains historical 2025 NOAA storm reports and cannot provide weather forecasts or future predictions.",
    ),
    (
        re.compile(
            r"\b(crop\s+damage\s+(?:in\s+)?dollars|insured\s+losses|fema\s+(?:grant|aid|payout)|"
            r"homeowner\s+name|victim\s+name|who\s+owned|stock\s+price|gdp|population)\b",
            re.IGNORECASE,
        ),
        "That information is not recorded in the NOAA storm reports or extracted fields.",
    ),
]

PLANNER_SYSTEM_PROMPT = f"""You are a structured query planner for Storm Desk, an insurance underwriting Q&A tool over hundreds of NOAA 2025 US storm reports.
Convert the user's plain-English question into a JSON QueryPlan. NEVER compute answers or write SQL.

Available structured columns per report:
- id, state, county, date (YYYY-MM-DD, all 2025), time, lat, lon, raw_text, summary
- event_type (one of: {", ".join(EVENT_TYPES)})
- deaths (int), injuries (int), property_damage_usd (number)
- hail_size_in (number), wind_speed_mph (number)
- tornado_rating (one of: {", ".join(TORNADO_RATINGS)})
- damaged categories (one or more of: {", ".join(DAMAGED_CATEGORIES)})

Choose ONE mode:
1. "analytical": for "how many", "count", "total", "sum", "biggest", "largest", "highest", "strongest", "deadliest", "most", "average", "which state/storm had the most/highest...".
   - operation: "count", "sum", "max", "min", "avg", "breakdown" (ALWAYS use "breakdown" + group_by="state" for questions like "which state had the most/highest X" or "by state"; likewise group_by="event_type" / "tornado_rating" / "damaged"), or "sum_and_max" (when asking for BOTH total AND highest/biggest, e.g. "total property damage in Texas and which storm had the highest").
   - metric: "reports", "deaths", "injuries", "property_damage_usd", "hail_size_in", "wind_speed_mph", or "tornado_rating".
   - group_by: null, "state", "event_type", "tornado_rating", or "damaged".
2. "retrieval": for "show me...", "list...", "find...", "which reports mention...", "what happened in...".
   - Put specific free-text search words/phrases in `filters.text_terms` (avoid generic words like "storm", "report", "show", "damage", "us").
   - For questions about hail (e.g. "what all has hail", "show me hail reports", "how many hail storms"), set `filters.event_types: ["Hail"]` (the SQL layer automatically matches both `event_type = 'Hail'` and any report with a non-null `hail_size_in`).
   - For questions about "unknown", "unspecified", "unclassified", or "missing" event types (e.g. "death of unknown event", "reports with no event type"), set `filters.event_type_is_null: true` and leave `event_types: []`.
   - Use `text_match_mode`: "all" when all terms must appear (e.g., ["trees", "house"]), or "any" when the user says "or" (e.g., "houses or vehicles").
3. "unanswerable": if the question asks for information NOT in the NOAA storm reports (insurance carriers, claims paid, policy numbers, deductibles, victim names, future forecasts, repair timelines, etc.). Set `unanswerable_reason` clearly.

Return ONLY valid JSON matching:
{{
  "mode": "analytical" | "retrieval" | "unanswerable",
  "operation": "count" | "sum" | "max" | "min" | "avg" | "breakdown" | "sum_and_max" | null,
  "metric": "reports" | "deaths" | "injuries" | "property_damage_usd" | "hail_size_in" | "wind_speed_mph" | "tornado_rating" | null,
  "group_by": "state" | "event_type" | "tornado_rating" | "damaged" | null,
  "top_n": 10,
  "filters": {{
    "state": "<Full US state name or null>",
    "county": "<County substring or null>",
    "event_types": [],
    "event_type_is_null": null,
    "damaged_categories": [],
    "tornado_ratings": [],
    "min_tornado_rating": null,
    "date_from": null,
    "date_to": null,
    "month": null,
    "min_wind_mph": null,
    "min_hail_in": null,
    "min_damage_usd": null,
    "has_deaths": null,
    "has_injuries": null,
    "has_damage_usd": null,
    "text_terms": [],
    "text_match_mode": "all"
  }},
  "unanswerable_reason": "<string or null>"
}}"""


_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "by", "can", "could", "did", "do", "does",
    "events", "event", "find", "for", "from", "get", "give", "had", "has", "have", "how", "i", "in",
    "into", "is", "it", "list", "many", "me", "mention", "mentioned", "mentioning", "more", "most",
    "my", "of", "on", "onto", "or", "report", "reported", "reports", "show", "some", "storm",
    "storms", "tell", "that", "the", "their", "them", "there", "these", "this", "to", "us", "was",
    "were", "what", "when", "where", "which", "who", "with", "would", "all", "any", "about", "there",
    "damage", "damaged", "damages", "caused", "causing", "hit", "hitting", "occurred", "happened",
    "during", "across", "near", "around", "over", "under", "fell", "fall", "falling", "down",
}


def _normalize_state(raw: str | None) -> str | None:
    if not raw:
        return None
    key = raw.strip().lower()
    return US_STATES.get(key, raw.strip())


def _extract_state_from_text(q_lower: str) -> str | None:
    # Check multi-word states first so "west virginia" beats "virginia"
    full_names = sorted({v for v in US_STATES.values()}, key=len, reverse=True)
    for name in full_names:
        if re.search(rf"\b{re.escape(name.lower())}\b", q_lower):
            return name
    # Check 2-letter abbreviations only when preceded by "in " or uppercase
    for abbr, full in US_STATES.items():
        if len(abbr) == 2 and abbr not in ("in", "or", "me", "hi", "ok", "id", "de", "la", "al", "ma", "oh"):
            if re.search(rf"\bin\s+{abbr}\b", q_lower):
                return full
    return None


def _extract_event_types(q_lower: str) -> list[str]:
    found: list[str] = []
    # Match longest event names first
    for et in sorted(EVENT_TYPES, key=len, reverse=True):
        if et.lower() in q_lower:
            found.append(et)
    if not found:
        if re.search(r"\btornado(?:es|s)?\b", q_lower):
            found.append("Tornado")
        if re.search(r"\bwildfire(?:s)?\b", q_lower):
            found.append("Wildfire")
        if re.search(r"\bflash\s+flood(?:s|ing)?\b", q_lower):
            found.append("Flash Flood")
        elif re.search(r"\bcoastal\s+flood(?:s|ing)?\b", q_lower):
            found.append("Coastal Flood")
        elif re.search(r"\bflood(?:s|ing)?\b", q_lower):
            found.append("Flood")
        if re.search(r"\bice\s+storm(?:s)?\b", q_lower):
            found.append("Ice Storm")
        if re.search(r"\bwinter\s+storm(?:s)?\b", q_lower):
            found.append("Winter Storm")
        if re.search(r"\bblizzard(?:s)?\b", q_lower):
            found.append("Blizzard")
        if re.search(r"\blightning\b", q_lower):
            found.append("Lightning")
        if re.search(r"\brip\s+current(?:s)?\b", q_lower):
            found.append("Rip Current")
        if re.search(r"\bmudslide(?:s)?|landslide(?:s)?|debris\s+flow\b", q_lower):
            found.append("Debris Flow")
        if re.search(r"\bdust\s+storm(?:s)?\b", q_lower):
            found.append("Dust Storm")
        if re.search(r"\bthunderstorm\s+wind(?:s)?\b", q_lower):
            found.append("Thunderstorm Wind")
    return list(dict.fromkeys(found))


def _extract_damaged_categories(q_lower: str) -> list[str]:
    mapping = [
        ("mobile homes", r"\bmobile\s+home(?:s)?|manufactured\s+home(?:s)?|trailer(?:s)?\b"),
        ("farm buildings", r"\bfarm\s+building(?:s)?|barn(?:s)?|grain\s+bin(?:s)?|silo(?:s)?\b"),
        ("power lines", r"\bpower\s*line(?:s)?|power\s+pole(?:s)?|utility\s+line(?:s)?\b"),
        ("homes", r"\b(?<!mobile\s)(?<!manufactured\s)home(?:s)?|house(?:s)?|residence(?:s)?\b"),
        ("businesses", r"\bbusiness(?:es)?|store(?:s)?|warehouse(?:s)?|commercial\b"),
        ("schools", r"\bschool(?:s)?\b"),
        ("churches", r"\bchurch(?:es)?\b"),
        ("vehicles", r"\bvehicle(?:s)?|car(?:s)?|truck(?:s)?|motorcycle(?:s)?|tractor(?:s)?\b"),
        ("trees", r"\btree(?:s)?\b"),
        ("roads", r"\broad(?:s|way|ways)?|highway(?:s)?|street(?:s)?|interstate\b"),
        ("bridges", r"\bbridge(?:s)?\b"),
        ("crops", r"\bcrop(?:s)?\b"),
        ("boats", r"\bboat(?:s)?\b"),
    ]
    found: list[str] = []
    for cat, pat in mapping:
        if re.search(pat, q_lower):
            found.append(cat)
    return found


def plan_question_heuristic(question: str) -> QueryPlan:
    """Deterministic zero-key query planner covering analytics, FTS5 retrieval, and refusals."""
    q = question.strip()
    q_lower = q.lower()

    # 1. Explicit out-of-scope / unanswerable checks
    for pattern, reason in _UNANSWERABLE_PATTERNS:
        if pattern.search(q):
            return QueryPlan(mode="unanswerable", unanswerable_reason=reason)

    filters = QueryFilters()
    filters.state = _extract_state_from_text(q_lower)

    # County extraction ("in Maricopa County")
    county_match = re.search(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\s+County\b", q)
    if county_match:
        filters.county = county_match.group(1)

    # Month filter ("in July", "during March")
    for m_name, m_num in MONTH_NAME_TO_NUM.items():
        if re.search(rf"\b(?:in|during|of|for)\s+{m_name}\b", q_lower):
            filters.month = m_num
            break

    # EF tornado ratings
    ef_matches = [f"EF{m}" for m in re.findall(r"\bEF[- ]?([0-5])\b", q, re.IGNORECASE)]
    if ef_matches:
        if re.search(r"\b(at\s+least|or\s+stronger|or\s+higher|\+|and\s+above)\b", q_lower):
            filters.min_tornado_rating = min(ef_matches)
        else:
            filters.tornado_ratings = sorted(set(ef_matches))

    # Numeric thresholds ("over 80 mph", "hail over 2 inches")
    wind_thresh = re.search(r"(?:over|above|greater\s+than|at\s+least|>=?)\s*(\d+(?:\.\d+)?)\s*mph", q_lower)
    if wind_thresh:
        filters.min_wind_mph = float(wind_thresh.group(1))
    hail_thresh = re.search(r"(?:over|above|greater\s+than|at\s+least|>=?)\s*(\d+(?:\.\d+)?)\s*inch", q_lower)
    if hail_thresh:
        filters.min_hail_in = float(hail_thresh.group(1))

    # Unknown / unspecified event_type ("death of unknown event", "reports with no event type")
    if re.search(
        r"\b(?:unknown|unspecified|unclassified|missing|null|no)\s+(?:storm\s+|weather\s+)?event(?:\s+type)?s?\b",
        q_lower,
    ):
        filters.event_type_is_null = True

    # Determine analytical vs retrieval intent
    wants_total = bool(re.search(r"\b(total|sum|combined|altogether)\b", q_lower))
    wants_max = bool(
        re.search(
            r"\b(biggest|largest|highest|strongest|worst|deadliest|most\s+expensive|maximum|max|top|most\s+damaging|most\s+severe)\b",
            q_lower,
        )
    )
    wants_min = bool(re.search(r"\b(smallest|lowest|minimum|min|weakest)\b", q_lower))
    wants_avg = bool(re.search(r"\b(average|avg|mean)\b", q_lower))
    wants_count = bool(re.search(r"\b(how\s+many|count|number\s+of)\b", q_lower))
    wants_breakdown = bool(re.search(r"\b(by\s+state|per\s+state|which\s+state|by\s+event\s+type|per\s+event|breakdown|by\s+rating)\b", q_lower))
    wants_show = bool(re.search(r"^\s*(show|find|list|get|give\s+me|search|which\s+reports\s+mention)\b", q_lower))

    is_analytical = (wants_total or wants_max or wants_min or wants_avg or wants_count or wants_breakdown) and not wants_show

    # Detect target metric
    metric: MetricName = "reports"
    if re.search(r"\b(property\s+damage|dollar|cost|damage\s+in\s+dollars|most\s+expensive|total\s+(?:reported\s+)?(?:property\s+)?damage)\b", q_lower):
        metric = "property_damage_usd"
    elif re.search(r"\b(death|deaths|fatalit(?:y|ies)|killed|deadliest|died)\b", q_lower):
        metric = "deaths"
    elif re.search(r"\b(injur(?:y|ies|ed))\b", q_lower):
        metric = "injuries"
    elif re.search(r"\b(wind\s+speed|wind\s+gust|gusts?|mph|windiest|strongest\s+wind)\b", q_lower):
        metric = "wind_speed_mph"
    elif re.search(r"\b(hail\s+size|largest\s+hail|biggest\s+hail|hailstone|hail)\b", q_lower) and (wants_max or wants_avg or wants_min):
        metric = "hail_size_in"
    elif re.search(r"\b(strongest\s+tornado|highest\s+ef|biggest\s+tornado|ef\s+rating)\b", q_lower):
        metric = "tornado_rating"

    if is_analytical:
        filters.event_types = _extract_event_types(q_lower)
        # Don't add hail as event_type filter if asking "largest hail size" across all reports
        if metric == "hail_size_in" and filters.event_types == ["Hail"]:
            filters.event_types = []
        if metric == "reports":
            filters.damaged_categories = _extract_damaged_categories(q_lower)
            if re.search(r"\b(fatal|deaths|fatalities|killed)\b", q_lower):
                filters.has_deaths = True
            if re.search(r"\b(injuries|injured)\b", q_lower):
                filters.has_injuries = True

        group_by: GroupByName | None = None
        if re.search(r"\b(by\s+state|per\s+state|which\s+state|states\s+had\s+the\s+most)\b", q_lower):
            group_by = "state"
        elif re.search(r"\b(by\s+event|per\s+event|event\s+types?)\b", q_lower):
            group_by = "event_type"
        elif re.search(r"\b(by\s+rating|by\s+ef)\b", q_lower):
            group_by = "tornado_rating"
        elif re.search(r"\b(most\s+(?:commonly\s+)?damaged|by\s+damage\s+category|what\s+was\s+damaged\s+most)\b", q_lower):
            group_by = "damaged"

        operation: OperationName
        if group_by is not None:
            operation = "breakdown"
        elif wants_total and wants_max:
            operation = "sum_and_max"
        elif wants_max:
            operation = "max"
        elif wants_min:
            operation = "min"
        elif wants_avg:
            operation = "avg"
        elif wants_total and metric != "reports":
            operation = "sum"
        elif wants_count:
            operation = "sum" if metric in ("deaths", "injuries") and "reports" not in q_lower else "count"
        else:
            operation = "count"

        return QueryPlan(
            mode="analytical",
            operation=operation,
            metric=metric,
            group_by=group_by,
            filters=filters,
        )

    if filters.event_type_is_null:
        if re.search(r"\b(death|deaths|fatalit(?:y|ies)|killed|died)\b", q_lower):
            filters.has_deaths = True
        if re.search(r"\b(injur(?:y|ies|ed))\b", q_lower):
            filters.has_injuries = True
        return QueryPlan(mode="retrieval", filters=filters)

    # Retrieval mode ("show me...", "which reports mention...", etc.)
    # Extract event_types only when explicitly named as storm type and not as pure free-text search
    filters.event_types = _extract_event_types(q_lower)
    # Build meaningful FTS5 search terms from the question
    q_for_terms = q_lower
    if filters.state:
        q_for_terms = re.sub(rf"\b{re.escape(filters.state.lower())}\b", " ", q_for_terms)
    if filters.county:
        q_for_terms = re.sub(rf"\b{re.escape(filters.county.lower())}\s+county\b", " ", q_for_terms)
    for et in filters.event_types:
        q_for_terms = re.sub(rf"\b{re.escape(et.lower())}s?\b", " ", q_for_terms)
    q_for_terms = re.sub(r"\bef[- ]?[0-5]\b", " ", q_for_terms)

    tokens = [
        tok
        for tok in re.findall(r"[a-z0-9]+", q_for_terms)
        if len(tok) >= 3 and tok not in _STOPWORDS and not tok.isdigit()
    ]
    # Keep distinct order-preserving keywords (cap at 5 so FTS5 isn't over-constrained)
    deduped_terms = list(dict.fromkeys(tokens))[:5]
    filters.text_terms = deduped_terms
    filters.text_match_mode = "any" if re.search(r"\bor\b", q_lower) and len(deduped_terms) >= 2 else "all"

    # If user gave no text terms and no filters at all, treat as general retrieval of top reports
    return QueryPlan(mode="retrieval", filters=filters)


def _llm_is_configured() -> bool:
    provider = os.getenv("LLM_PROVIDER", "gemini").lower().strip()
    if provider == "gemini":
        return bool(os.getenv("GEMINI_API_KEY", "").strip())
    if provider == "groq":
        return bool(os.getenv("GROQ_API_KEY", "").strip())
    if provider == "ollama":
        return bool(os.getenv("OLLAMA_MODEL", "").strip())
    return False


def _sanitize_plan(plan: QueryPlan) -> QueryPlan:
    """Validate and normalize enum fields inside an LLM-generated QueryPlan."""
    valid_events = {e.lower(): e for e in EVENT_TYPES}
    valid_damaged = {d.lower(): d for d in DAMAGED_CATEGORIES}
    valid_ef = set(TORNADO_RATINGS)

    plan.filters.state = _normalize_state(plan.filters.state)
    raw_events = plan.filters.event_types
    null_tokens = {"unknown", "unspecified", "unclassified", "none", "null", "missing"}
    if any(e.strip().lower() in null_tokens for e in raw_events):
        plan.filters.event_type_is_null = True
    plan.filters.event_types = [
        valid_events[e.lower()] for e in raw_events if e.lower() in valid_events
    ]
    plan.filters.damaged_categories = [
        valid_damaged[d.lower()] for d in plan.filters.damaged_categories if d.lower() in valid_damaged
    ]
    plan.filters.tornado_ratings = [
        r.upper().replace("-", "")
        for r in plan.filters.tornado_ratings
        if r.upper().replace("-", "") in valid_ef
    ]
    if plan.filters.min_tornado_rating:
        cleaned_ef = plan.filters.min_tornado_rating.upper().replace("-", "")
        plan.filters.min_tornado_rating = cleaned_ef if cleaned_ef in valid_ef else None
    return plan


def plan_question(question: str, use_llm: bool = True) -> tuple[QueryPlan, str]:
    """Produce a structured QueryPlan and return `(plan, planner_used)`."""
    # Always run fast deterministic refusal guardrails first
    for pattern, reason in _UNANSWERABLE_PATTERNS:
        if pattern.search(question):
            return QueryPlan(mode="unanswerable", unanswerable_reason=reason), "guardrail"

    if use_llm and _llm_is_configured():
        provider = os.getenv("LLM_PROVIDER", "gemini").lower().strip()
        qa_model = (
            os.getenv("GEMINI_QA_MODEL", "").strip() or os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite").strip()
            if provider == "gemini"
            else None
        )
        try:
            client = LLMClient(provider=provider, model=qa_model, timeout=20.0)
            try:
                raw_json = client.complete_json(
                    PLANNER_SYSTEM_PROMPT,
                    f"Question: {question.strip()}",
                    max_http_retries=2,
                    expect_records=False,
                )
            finally:
                client.close()
            # Unwrap if wrapped in {"records": [...]} by _parse_json_response
            if "mode" not in raw_json and "records" in raw_json and raw_json["records"]:
                raw_json = raw_json["records"][0]
            plan = _sanitize_plan(QueryPlan.model_validate(raw_json))
            return plan, f"llm:{provider} ({client.model})"
        except Exception:
            # Seamlessly fall back to deterministic heuristic planner if free tier errors/throttles
            pass

    return plan_question_heuristic(question), "heuristic"
