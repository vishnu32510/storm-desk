"""Deterministic validator and human-audit checker for Storm Desk records.jsonl.

Hard errors fail validation and should trigger an automated retry with error feedback.
Soft warnings surface likely extraction traps (knots, multi-county EF ratings, wildfire
suppression costs, missed figures) for human review in Step 4.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from extraction.schema import StormRecord

QUOTED_FIELDS: tuple[str, ...] = (
    "event_type",
    "deaths",
    "injuries",
    "property_damage_usd",
    "hail_size_in",
    "wind_speed_mph",
    "tornado_rating",
)

_DEATH_TERMS_RE = re.compile(
    r"\b(death|deaths|fatalit(?:y|ies)|dead|died|killed|drown(?:ed|ing)?|casualt(?:y|ies)|"
    r"loss of life|body|bodies|electrocuted|perished|deceased)\b",
    re.IGNORECASE,
)
_INJURY_TERMS_RE = re.compile(
    r"\b(injur(?:y|ies|ed)|hurt|hospitalized|wounded|casualt(?:y|ies)|medical attention)\b",
    re.IGNORECASE,
)
_KNOT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:kt|kts|knot|knots)\b", re.IGNORECASE)
_MPH_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:mph|miles\s+per\s+hour)\b",
    re.IGNORECASE,
)
_EF_RATED_RE = re.compile(r"\bEF[- ]?([0-5])\b", re.IGNORECASE)
_EFU_RE = re.compile(r"\bEF[- ]?U\b", re.IGNORECASE)
_DOLLAR_RE = re.compile(
    r"(?:\$\s?[\d,]+(?:\.\d+)?\s*(?:[kKmMbB]|thousand|million|billion)?\b|"
    r"\b\d+(?:\.\d+)?\s*(?:thousand|million|billion)\b)",
    re.IGNORECASE,
)
_DOLLAR_PARSE_RE = re.compile(
    r"(?:\$\s*([\d,]+(?:\.\d+)?)\s*(thousand|million|billion|[kKmMbB])?\b|"
    r"\b([\d,]+(?:\.\d+)?)\s*(thousand|million|billion)\b)",
    re.IGNORECASE,
)
_DOLLAR_MULTIPLIERS: dict[str, float] = {
    "k": 1_000.0,
    "thousand": 1_000.0,
    "m": 1_000_000.0,
    "million": 1_000_000.0,
    "b": 1_000_000_000.0,
    "billion": 1_000_000_000.0,
}
_NOAA_HAIL_SIZE_PATTERNS: tuple[tuple[re.Pattern[str], float], ...] = (
    (re.compile(r"\bpea\b", re.IGNORECASE), 0.25),
    (re.compile(r"\b(?:small\s+marble|mothball|marble)\b", re.IGNORECASE), 0.50),
    (re.compile(r"\bpenny\b", re.IGNORECASE), 0.75),
    (re.compile(r"\bnickel\b", re.IGNORECASE), 0.88),
    (re.compile(r"\bquarter\b", re.IGNORECASE), 1.00),
    (re.compile(r"\bhalf[\s-]?dollar\b", re.IGNORECASE), 1.25),
    (re.compile(r"\b(?:walnut|ping[\s-]?pong(?:\s+ball)?)\b", re.IGNORECASE), 1.50),
    (re.compile(r"\bgolf[\s-]?ball\b", re.IGNORECASE), 1.75),
    (re.compile(r"\b(?:hen[\s-]?egg|lime)\b", re.IGNORECASE), 2.00),
    (re.compile(r"\btennis[\s-]?ball\b", re.IGNORECASE), 2.50),
    (re.compile(r"\bbaseball\b", re.IGNORECASE), 2.75),
    (re.compile(r"\b(?:tea[\s-]?cup|large\s+apple)\b", re.IGNORECASE), 3.00),
    (re.compile(r"\bsoftball\b", re.IGNORECASE), 4.00),
    (re.compile(r"\bgrapefruit\b", re.IGNORECASE), 4.50),
    (re.compile(r"\b(?:dvd(?:-?size)?|cd(?:-?size)?)\b", re.IGNORECASE), 4.75),
)
_HAIL_INCHES_RE = re.compile(
    r"(?:between\s+(\d+(?:\.\d+)?)\s+and\s+)?(\d+(?:\.\d+)?)\s*(?:inches|inch|in\b|\")",
    re.IGNORECASE,
)
_HAIL_FRACTION_RE = re.compile(
    r"\b(\d+)\s+(\d+)/(\d+)\s*(?:inches|inch|in\b|\")",
    re.IGNORECASE,
)


def parse_dollar_amounts(text: str) -> list[float]:
    """Deterministically parse dollar/unit figures (e.g. '$500 thousand', '$ 5.0M', '5 million')."""
    amounts: list[float] = []
    for m in _DOLLAR_PARSE_RE.finditer(text):
        num_str = m.group(1) or m.group(3)
        unit = (m.group(2) or m.group(4) or "").lower()
        if not num_str:
            continue
        base = float(num_str.replace(",", ""))
        mult = _DOLLAR_MULTIPLIERS.get(unit, 1.0)
        amounts.append(round(base * mult, 2))
    return amounts


def parse_hail_sizes_in(text: str) -> list[float]:
    """Deterministically parse NOAA hail size words and numeric inch diameters from a quote."""
    sizes: list[float] = []
    for m in _HAIL_FRACTION_RE.finditer(text):
        whole, num, den = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if den:
            sizes.append(round(whole + num / den, 2))
    for m in _HAIL_INCHES_RE.finditer(text):
        if m.group(1):
            sizes.append(float(m.group(1)))
        sizes.append(float(m.group(2)))
    for pattern, inches in _NOAA_HAIL_SIZE_PATTERNS:
        if pattern.search(text):
            sizes.append(inches)
    return sizes
_HAIL_SIZE_RE = re.compile(
    r"\b(hail(?:stone|stones)?)\b.{0,80}\b("
    r"pea|marble|penny|dime|nickel|quarter|half[\s-]?dollar|walnut|ping[\s-]?pong|"
    r"golf[\s-]?ball|hen[\s-]?egg|egg|tennis[\s-]?ball|baseball|tea[\s-]?cup|"
    r"softball|grapefruit|dvd|cd|lime|lemon|peach|apple|\d+(?:\.\d+)?\s*inch"
    r")",
    re.IGNORECASE | re.DOTALL,
)
_HAIL_SIZE_REV_RE = re.compile(
    r"\b("
    r"pea|marble|penny|dime|nickel|quarter|half[\s-]?dollar|walnut|ping[\s-]?pong|"
    r"golf[\s-]?ball|hen[\s-]?egg|tennis[\s-]?ball|baseball|tea[\s-]?cup|"
    r"softball|grapefruit|dvd|cd|\d+(?:\.\d+)?\s*inch(?:es)?"
    r")[\s-]*(?:sized?|diameter)?\s*(?:of\s+)?hail",
    re.IGNORECASE,
)
_WILDFIRE_SUPPRESSION_RE = re.compile(
    r"no structures had been destroyed.{0,40}cost\s*\$\s*[\d\.]+",
    re.IGNORECASE | re.DOTALL,
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<!\bSt)(?<!\bDr)(?<!\bMr)(?<!\bMs)(?<!\bMt)(?<!\bRd)(?<!\bAve)(?<!\bU\.S)[.!?]\s+[A-Z]")


@dataclass
class ValidationResult:
    report_id: str
    valid: bool
    record: StormRecord | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _check_quote_verbatim(field_name: str, quote: str, raw_text: str) -> str | None:
    """Return an error string if `quote` is not an exact substring of `raw_text`."""
    if quote in raw_text:
        return None
    if quote.strip() in raw_text:
        return (
            f"{field_name}.quote has extra leading/trailing whitespace not in raw text: {quote!r}"
        )
    if quote.lower() in raw_text.lower():
        return (
            f"{field_name}.quote differs in capitalization from raw text; "
            f"copy exact characters: {quote!r}"
        )
    collapsed_quote = " ".join(quote.split())
    collapsed_raw = " ".join(raw_text.split())
    if collapsed_quote in collapsed_raw:
        return (
            f"{field_name}.quote changed whitespace/newlines from raw text; "
            f"use a single-line verbatim span or exact raw characters: {quote!r}"
        )
    return (
        f"{field_name}.quote is NOT an exact verbatim substring of the report text: {quote!r}"
    )


def validate_record(
    raw_record: dict[str, Any] | StormRecord,
    raw_text: str,
    expected_id: str | None = None,
) -> ValidationResult:
    """Validate a single extracted record against schema, verbatim quotes, and domain guards."""
    report_id = (
        raw_record.id
        if isinstance(raw_record, StormRecord)
        else str(raw_record.get("id", expected_id or "UNKNOWN"))
    )
    errors: list[str] = []
    warnings: list[str] = []

    if isinstance(raw_record, StormRecord):
        record = raw_record
    else:
        try:
            record = StormRecord.model_validate(raw_record)
        except ValidationError as exc:
            for err in exc.errors():
                loc = ".".join(str(part) for part in err["loc"])
                errors.append(f"Schema error at {loc}: {err['msg']}")
            return ValidationResult(report_id=report_id, valid=False, errors=errors)

    if expected_id is not None and record.id != expected_id:
        errors.append(f"id mismatch: expected {expected_id!r}, got {record.id!r}")

    # 1. Verbatim exact-substring checks (NEVER strip/sanitize raw_text, preserving \ufffd)
    for field_name in QUOTED_FIELDS:
        pair = getattr(record, field_name)
        if pair.quote is not None:
            err = _check_quote_verbatim(field_name, pair.quote, raw_text)
            if err:
                errors.append(err)

    for idx, item in enumerate(record.damaged):
        err = _check_quote_verbatim(f"damaged[{idx}] ({item.value})", item.quote, raw_text)
        if err:
            errors.append(err)

    # 2. Hard semantic guards that prevent common auto-scoring failures
    if record.deaths.value == 0 and record.deaths.quote is not None:
        if not _DEATH_TERMS_RE.search(record.deaths.quote):
            errors.append(
                "deaths.value is 0 but deaths.quote does not mention deaths/fatalities "
                f"(leave deaths null when only injuries are mentioned): {record.deaths.quote!r}"
            )

    if record.injuries.value == 0 and record.injuries.quote is not None:
        if not _INJURY_TERMS_RE.search(record.injuries.quote):
            errors.append(
                "injuries.value is 0 but injuries.quote does not mention injuries: "
                f"{record.injuries.quote!r}"
            )

    if record.tornado_rating.value is not None and record.tornado_rating.quote is not None:
        if _EFU_RE.search(record.tornado_rating.quote) and not _EF_RATED_RE.search(
            record.tornado_rating.quote
        ):
            errors.append(
                "tornado_rating extracted from an EF-U quote; EF-U must be null."
            )

    # Deterministic unit-conversion checks (zero LLM arithmetic errors)
    if record.wind_speed_mph.value is not None and record.wind_speed_mph.quote is not None:
        quote_knots = [float(m.group(1)) for m in _KNOT_RE.finditer(record.wind_speed_mph.quote)]
        quote_mph = [float(m.group(1)) for m in _MPH_RE.finditer(record.wind_speed_mph.quote)]
        val_mph = float(record.wind_speed_mph.value)
        if quote_knots and not quote_mph:
            max_kt = max(quote_knots)
            expected_mph = round(max_kt * 1.15, 2)
            if not math.isclose(val_mph, expected_mph, abs_tol=0.1):
                errors.append(
                    f"wind_speed_mph={record.wind_speed_mph.value} does not match deterministic "
                    f"knots conversion ({max_kt} kt * 1.15 = {expected_mph} mph)."
                )
        elif quote_mph and not quote_knots:
            if not any(math.isclose(val_mph, m_val, abs_tol=0.5) for m_val in quote_mph):
                errors.append(
                    f"wind_speed_mph={record.wind_speed_mph.value} does not match mph value(s) "
                    f"{quote_mph} in quote {record.wind_speed_mph.quote!r}."
                )

    if record.property_damage_usd.value is not None and record.property_damage_usd.quote is not None:
        parsed_dollars = parse_dollar_amounts(record.property_damage_usd.quote)
        if parsed_dollars:
            val_usd = float(record.property_damage_usd.value)
            valid_targets = list(parsed_dollars)
            if len(parsed_dollars) > 1:
                valid_targets.append(round(sum(parsed_dollars), 2))
            if not any(math.isclose(val_usd, target, rel_tol=1e-4, abs_tol=1.0) for target in valid_targets):
                expected_str = ", ".join(f"{int(t) if t.is_integer() else t}" for t in valid_targets)
                errors.append(
                    f"property_damage_usd={record.property_damage_usd.value} does not match "
                    f"deterministic dollar conversion from quote {record.property_damage_usd.quote!r} "
                    f"(expected one of: {expected_str})."
                )

    if record.hail_size_in.value is not None and record.hail_size_in.quote is not None:
        parsed_hail = parse_hail_sizes_in(record.hail_size_in.quote)
        if parsed_hail:
            expected_hail = max(parsed_hail)
            if not math.isclose(float(record.hail_size_in.value), expected_hail, abs_tol=0.05):
                errors.append(
                    f"hail_size_in={record.hail_size_in.value} does not match deterministic NOAA "
                    f"hail size conversion from quote {record.hail_size_in.quote!r} "
                    f"(expected {expected_hail} in)."
                )

    # 3. Soft audit warnings for Step 4 manual verification
    if _SENTENCE_SPLIT_RE.search(record.summary):
        warnings.append(f"summary may contain more than one sentence: {record.summary!r}")

    # Check if raw text mentions a higher wind speed (mph or knots*1.15) than extracted
    all_wind_candidates: list[float] = []
    for m in _MPH_RE.finditer(raw_text):
        all_wind_candidates.append(float(m.group(1)))
    for m in _KNOT_RE.finditer(raw_text):
        all_wind_candidates.append(round(float(m.group(1)) * 1.15, 2))
    if all_wind_candidates:
        max_found = max(all_wind_candidates)
        if record.wind_speed_mph.value is None:
            warnings.append(
                f"wind_speed_mph is null, but text contains wind speed up to {max_found} mph."
            )
        elif float(record.wind_speed_mph.value) + 1.0 < max_found:
            warnings.append(
                f"wind_speed_mph={record.wind_speed_mph.value}, but text mentions up to {max_found} mph."
            )

    # Check EF ratings present in text
    ef_ratings_in_text = sorted({f"EF{m.group(1)}" for m in _EF_RATED_RE.finditer(raw_text)})
    if ef_ratings_in_text and record.tornado_rating.value is None:
        warnings.append(
            f"tornado_rating is null, but text mentions {ef_ratings_in_text}."
        )
    elif len(ef_ratings_in_text) > 1:
        warnings.append(
            f"Multiple EF ratings in narrative ({ef_ratings_in_text}); extracted {record.tornado_rating.value} — audit county scope."
        )

    # Check dollar amounts / wildfire suppression cost trap
    if _WILDFIRE_SUPPRESSION_RE.search(raw_text) and record.property_damage_usd.value is not None:
        warnings.append(
            "Wildfire suppression cost trap: text says 'no structures had been destroyed' with 'cost $...'; "
            "verify property_damage_usd should be null."
        )
    elif _DOLLAR_RE.search(raw_text) and record.property_damage_usd.value is None:
        if not _WILDFIRE_SUPPRESSION_RE.search(raw_text):
            warnings.append(
                "property_damage_usd is null, but text mentions a dollar/million/thousand amount."
            )

    # Check hail sizes
    if record.hail_size_in.value is None and (
        _HAIL_SIZE_RE.search(raw_text) or _HAIL_SIZE_REV_RE.search(raw_text)
    ):
        warnings.append("hail_size_in is null, but text mentions hail with a size descriptor.")

    # Check deaths / injuries keywords
    if record.deaths.value is None and _DEATH_TERMS_RE.search(raw_text):
        warnings.append("deaths is null, but text contains fatality/death keywords — verify.")
    if record.injuries.value is None and _INJURY_TERMS_RE.search(raw_text):
        warnings.append("injuries is null, but text contains injury keywords — verify.")

    return ValidationResult(
        report_id=record.id,
        valid=len(errors) == 0,
        record=record if len(errors) == 0 else None,
        errors=errors,
        warnings=warnings,
    )


def resolve_csv_files(csv_path: Path) -> list[Path]:
    """Resolve either a single `.csv` file or all `*.csv` files inside a directory."""
    if not csv_path.exists():
        raise FileNotFoundError(f"Missing required CSV file or directory: {csv_path}")
    if csv_path.is_dir():
        files = sorted(p for p in csv_path.glob("*.csv") if p.is_file())
        if not files:
            raise FileNotFoundError(f"No .csv files found in directory: {csv_path}")
        return files
    return [csv_path]


def resolve_jsonl_files(jsonl_path: Path | None) -> list[Path]:
    """Resolve either a single `.jsonl` file or all `*.jsonl` shards inside a directory."""
    if jsonl_path is None or not jsonl_path.exists():
        return []
    if jsonl_path.is_dir():
        return sorted(p for p in jsonl_path.glob("*.jsonl") if p.is_file())
    return [jsonl_path]


def load_reports_csv(csv_path: Path) -> dict[str, dict[str, str]]:
    """Load one CSV file or all `*.csv` files in a directory keyed by report id."""
    reports: dict[str, dict[str, str]] = {}
    for file_path in resolve_csv_files(csv_path):
        with file_path.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                reports[row["id"]] = row
    return reports


def validate_jsonl_file(
    csv_path: Path,
    jsonl_path: Path,
) -> tuple[list[ValidationResult], list[str], list[str]]:
    """Validate an entire records.jsonl file against storm_reports.csv.

    Returns (results, missing_ids, duplicate_ids).
    """
    reports = load_reports_csv(csv_path)
    results: list[ValidationResult] = []
    seen_ids: set[str] = set()
    duplicate_ids: list[str] = []

    with jsonl_path.open("r", encoding="utf-8") as f:
        for line_no, raw_line in enumerate(f, start=1):
            line = raw_line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError as exc:
                results.append(
                    ValidationResult(
                        report_id=f"LINE-{line_no}",
                        valid=False,
                        errors=[f"Invalid JSON on line {line_no}: {exc}"],
                    )
                )
                continue

            rid = str(payload.get("id", f"LINE-{line_no}"))
            if rid in seen_ids:
                duplicate_ids.append(rid)
            seen_ids.add(rid)

            if rid not in reports:
                results.append(
                    ValidationResult(
                        report_id=rid,
                        valid=False,
                        errors=[f"Report id {rid!r} does not exist in {csv_path.name}"],
                    )
                )
                continue

            results.append(
                validate_record(payload, raw_text=reports[rid]["text"], expected_id=rid)
            )

    missing_ids = [rid for rid in reports if rid not in seen_ids]
    return results, missing_ids, duplicate_ids


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate Storm Desk records.jsonl against storm_reports.csv")
    parser.add_argument(
        "--csv",
        type=Path,
        default=Path("data/source"),
        help="Path to a storm reports CSV file or directory of *.csv files",
    )
    parser.add_argument(
        "--jsonl",
        type=Path,
        default=Path("data/out/records.jsonl"),
        help="Path to extracted records JSONL",
    )
    parser.add_argument("--show-warnings", action="store_true", help="Print all soft audit warnings")
    args = parser.parse_args(argv)

    if not args.csv.exists():
        print(f"ERROR: CSV file not found: {args.csv}", file=sys.stderr)
        return 2
    if not args.jsonl.exists():
        print(f"ERROR: JSONL file not found: {args.jsonl}", file=sys.stderr)
        return 2

    results, missing_ids, duplicate_ids = validate_jsonl_file(args.csv, args.jsonl)
    valid_count = sum(1 for r in results if r.valid)
    error_results = [r for r in results if not r.valid]
    warning_results = [r for r in results if r.warnings]

    print(f"Validated {len(results)} records: {valid_count} valid, {len(error_results)} failed")
    print(f"Missing report IDs: {len(missing_ids)} | Duplicate IDs: {len(duplicate_ids)}")
    print(f"Records with soft audit warnings: {len(warning_results)}")

    if duplicate_ids:
        print(f"\nDuplicate IDs: {duplicate_ids[:20]}")
    if missing_ids:
        print(f"\nMissing IDs (first 20): {missing_ids[:20]}")

    if error_results:
        print("\n=== HARD VALIDATION ERRORS ===")
        for res in error_results:
            print(f"[{res.report_id}]")
            for err in res.errors:
                print(f"  - {err}")

    if args.show_warnings and warning_results:
        print("\n=== SOFT AUDIT WARNINGS (for human review) ===")
        for res in warning_results:
            print(f"[{res.report_id}]")
            for warn in res.warnings:
                print(f"  * {warn}")

    return 0 if (not error_results and not missing_ids and not duplicate_ids) else 1


if __name__ == "__main__":
    raise SystemExit(main())
