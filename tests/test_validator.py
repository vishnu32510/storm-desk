"""Unit tests for Storm Desk Pydantic schema and deterministic quote validator."""

from __future__ import annotations

from pathlib import Path

from extraction.validator import load_reports_csv, validate_record

WORKED_EXAMPLE_TEXT = (
    "Significant wind damage at the Phoenix Zoo in Tempe in the form of approximately "
    "a dozen downed trees and a couple of large zoo light displays blown over. The damage "
    "caused the closure of the zoo for approximately four days with an estimated $300,000 "
    "worth of damage. Wind gusts were estimated upwards of 70 mph. Timing estimated from "
    "radar. No injuries reported."
)


def _worked_example_record() -> dict:
    return {
        "id": "EXAMPLE-1",
        "event_type": {
            "value": "Thunderstorm Wind",
            "quote": "Significant wind damage at the Phoenix Zoo",
        },
        "deaths": {"value": None, "quote": None},
        "injuries": {"value": 0, "quote": "No injuries reported."},
        "property_damage_usd": {
            "value": 300000,
            "quote": "an estimated $300,000 worth of damage",
        },
        "hail_size_in": {"value": None, "quote": None},
        "wind_speed_mph": {
            "value": 70,
            "quote": "Wind gusts were estimated upwards of 70 mph.",
        },
        "tornado_rating": {"value": None, "quote": None},
        "damaged": [
            {"value": "trees", "quote": "approximately a dozen downed trees"},
            {
                "value": "other",
                "quote": "a couple of large zoo light displays blown over",
            },
        ],
        "summary": (
            "Winds of 70 mph or more downed about a dozen trees and light displays "
            "at the Phoenix Zoo, closing it for about four days; damage estimated at $300,000."
        ),
    }


def test_worked_example_passes_cleanly() -> None:
    res = validate_record(_worked_example_record(), WORKED_EXAMPLE_TEXT, expected_id="EXAMPLE-1")
    assert res.valid is True
    assert res.errors == []
    assert res.warnings == []
    assert res.record is not None
    assert res.record.property_damage_usd.value == 300000
    assert res.record.wind_speed_mph.value == 70


def test_paraphrased_or_recased_quote_fails() -> None:
    rec = _worked_example_record()
    rec["wind_speed_mph"]["quote"] = "wind gusts were estimated upwards of 70 mph."  # lowercase 'w'
    res = validate_record(rec, WORKED_EXAMPLE_TEXT, expected_id="EXAMPLE-1")
    assert res.valid is False
    assert any("capitalization" in e for e in res.errors)


def test_pair_consistency_enforced() -> None:
    rec = _worked_example_record()
    rec["deaths"] = {"value": None, "quote": "No injuries reported."}
    res = validate_record(rec, WORKED_EXAMPLE_TEXT, expected_id="EXAMPLE-1")
    assert res.valid is False
    assert any("quote must be null" in e for e in res.errors)


def test_deaths_zero_from_injuries_quote_fails() -> None:
    rec = _worked_example_record()
    rec["deaths"] = {"value": 0, "quote": "No injuries reported."}
    res = validate_record(rec, WORKED_EXAMPLE_TEXT, expected_id="EXAMPLE-1")
    assert res.valid is False
    assert any("deaths.value is 0" in e for e in res.errors)


def test_efu_rejected_and_ef_hyphen_normalized() -> None:
    text = "The tornado was rated EF-U (Unknown) in an open field."
    rec = _worked_example_record()
    rec["id"] = "TEST-EFU"
    rec["event_type"] = {"value": "Tornado", "quote": "The tornado"}
    rec["injuries"] = {"value": None, "quote": None}
    rec["property_damage_usd"] = {"value": None, "quote": None}
    rec["wind_speed_mph"] = {"value": None, "quote": None}
    rec["damaged"] = []
    rec["tornado_rating"] = {"value": "EF-U", "quote": "rated EF-U (Unknown)"}
    rec["summary"] = "An unrated EF-U tornado touched down in an open field."

    res = validate_record(rec, text, expected_id="TEST-EFU")
    assert res.valid is False
    assert any("EF-U" in e for e in res.errors)

    text2 = "Survey determined an EF-2 tornado with max winds of 115 mph."
    rec["event_type"] = {"value": "Tornado", "quote": "EF-2 tornado"}
    rec["wind_speed_mph"] = {"value": 115, "quote": "max winds of 115 mph"}
    rec["tornado_rating"] = {"value": "EF-2", "quote": "EF-2 tornado"}
    res2 = validate_record(rec, text2, expected_id="TEST-EFU")
    assert res2.valid is True
    assert res2.record is not None
    assert res2.record.tornado_rating.value == "EF2"


def test_knots_unconverted_fails_and_converted_passes() -> None:
    text = "Outflow winds from a thunderstorm of up to 39 to 48 knots were observed near the site."
    rec = {
        "id": "SD-0033",
        "event_type": {"value": "Thunderstorm Wind", "quote": "Outflow winds from a thunderstorm"},
        "deaths": {"value": None, "quote": None},
        "injuries": {"value": None, "quote": None},
        "property_damage_usd": {"value": None, "quote": None},
        "hail_size_in": {"value": None, "quote": None},
        "wind_speed_mph": {"value": 48, "quote": "39 to 48 knots"},
        "tornado_rating": {"value": None, "quote": None},
        "damaged": [],
        "summary": "Thunderstorm outflow winds reached 48 knots near the site.",
    }
    bad = validate_record(rec, text, expected_id="SD-0033")
    assert bad.valid is False
    assert any("55.2 mph" in e for e in bad.errors)

    rec["wind_speed_mph"]["value"] = 55.2
    good = validate_record(rec, text, expected_id="SD-0033")
    assert good.valid is True
    assert good.record is not None
    assert good.record.wind_speed_mph.value == 55.2


def test_summary_word_limit_enforced() -> None:
    rec = _worked_example_record()
    rec["summary"] = " ".join(["word"] * 31) + "."
    res = validate_record(rec, WORKED_EXAMPLE_TEXT, expected_id="EXAMPLE-1")
    assert res.valid is False
    assert any("31 words" in e for e in res.errors)


def test_replacement_char_preserved_verbatim() -> None:
    csv_path = Path(__file__).resolve().parent.parent / "data/source/storm_reports.csv"
    reports = load_reports_csv(csv_path)
    raw = reports["SD-0091"]["text"]
    assert "\ufffd" in raw
    idx = raw.index("\ufffd")
    verbatim_span = raw[max(0, idx - 10) : idx + 10]
    sanitized_span = verbatim_span.replace("\ufffd", "")

    rec = {
        "id": "SD-0091",
        "event_type": {"value": "Thunderstorm Wind", "quote": verbatim_span},
        "deaths": {"value": None, "quote": None},
        "injuries": {"value": None, "quote": None},
        "property_damage_usd": {"value": None, "quote": None},
        "hail_size_in": {"value": None, "quote": None},
        "wind_speed_mph": {"value": None, "quote": None},
        "tornado_rating": {"value": None, "quote": None},
        "damaged": [],
        "summary": "Storm report SD-0091 experienced wind damage.",
    }
    assert validate_record(rec, raw, expected_id="SD-0091").valid is True

    rec["event_type"]["quote"] = sanitized_span
    assert validate_record(rec, raw, expected_id="SD-0091").valid is False


def test_wildfire_suppression_cost_soft_warning() -> None:
    text = "The wildfire burned 469 acres, no structures had been destroyed, and it had cost $ 5.0M."
    rec = {
        "id": "SD-0075",
        "event_type": {"value": "Wildfire", "quote": "The wildfire"},
        "deaths": {"value": None, "quote": None},
        "injuries": {"value": None, "quote": None},
        "property_damage_usd": {"value": 5000000, "quote": "cost $ 5.0M"},
        "hail_size_in": {"value": None, "quote": None},
        "wind_speed_mph": {"value": None, "quote": None},
        "tornado_rating": {"value": None, "quote": None},
        "damaged": [],
        "summary": "Wildfire burned 469 acres with no structures destroyed.",
    }
    res = validate_record(rec, text, expected_id="SD-0075")
    assert res.valid is True
    assert any("Wildfire suppression cost trap" in w for w in res.warnings)

    rec["property_damage_usd"] = {"value": None, "quote": None}
    res_clean = validate_record(rec, text, expected_id="SD-0075")
    assert res_clean.valid is True
    assert res_clean.warnings == []


def test_deterministic_knots_conversion_exact_math() -> None:
    text = "The station measured a peak gust of 67kt at 617am AKDT."
    rec = {
        "id": "SD-0119",
        "event_type": {"value": "High Wind", "quote": "measured a peak gust of 67kt"},
        "deaths": {"value": None, "quote": None},
        "injuries": {"value": None, "quote": None},
        "property_damage_usd": {"value": None, "quote": None},
        "hail_size_in": {"value": None, "quote": None},
        "wind_speed_mph": {"value": 76, "quote": "peak gust of 67kt"},
        "tornado_rating": {"value": None, "quote": None},
        "damaged": [],
        "summary": "High winds reached a peak gust of 67 knots in Sitka.",
    }
    wrong = validate_record(rec, text, expected_id="SD-0119")
    assert wrong.valid is False
    assert any("77.05 mph" in e for e in wrong.errors)

    rec["wind_speed_mph"]["value"] = 77.05
    right = validate_record(rec, text, expected_id="SD-0119")
    assert right.valid is True


def test_deterministic_dollar_multiplier_validation() -> None:
    text = "Flooding caused at least $2.5 million in damage to public infrastructure."
    rec = {
        "id": "SD-0206",
        "event_type": {"value": "Flood", "quote": "Flooding"},
        "deaths": {"value": None, "quote": None},
        "injuries": {"value": None, "quote": None},
        "property_damage_usd": {"value": 250000, "quote": "at least $2.5 million in damage"},
        "hail_size_in": {"value": None, "quote": None},
        "wind_speed_mph": {"value": None, "quote": None},
        "tornado_rating": {"value": None, "quote": None},
        "damaged": [],
        "summary": "Flooding caused at least $2.5 million in public infrastructure damage.",
    }
    # Dropped zero caught deterministically
    bad = validate_record(rec, text, expected_id="SD-0206")
    assert bad.valid is False
    assert any("2500000" in e for e in bad.errors)

    rec["property_damage_usd"]["value"] = 2500000
    assert validate_record(rec, text, expected_id="SD-0206").valid is True

    # Multi-figure quote (SD-0056 style) accepts exact sum or component
    text_multi = "debris cost was $2.65 million and bridge replacement estimated at $13.2 million."
    rec["event_type"]["quote"] = "debris cost"
    rec["property_damage_usd"] = {"value": 15850000, "quote": text_multi}
    assert validate_record(rec, text_multi, expected_id="SD-0206").valid is True


def test_deterministic_noaa_hail_size_validation() -> None:
    text = "Reported hail ranged in size from golf ball to DVD-size. No damage was reported."
    rec = {
        "id": "SD-0044",
        "event_type": {"value": "Hail", "quote": "Reported hail"},
        "deaths": {"value": None, "quote": None},
        "injuries": {"value": None, "quote": None},
        "property_damage_usd": {"value": None, "quote": None},
        "hail_size_in": {"value": 1.75, "quote": "golf ball to DVD-size"},
        "wind_speed_mph": {"value": None, "quote": None},
        "tornado_rating": {"value": None, "quote": None},
        "damaged": [],
        "summary": "Hail up to DVD-size fell across King County with no damage reported.",
    }
    bad = validate_record(rec, text, expected_id="SD-0044")
    assert bad.valid is False
    assert any("4.75 in" in e for e in bad.errors)

    rec["hail_size_in"]["value"] = 4.75
    assert validate_record(rec, text, expected_id="SD-0044").valid is True

    text_dec = "giant size hail stones that measured between 5.51 and 5.87 inches in diameter."
    rec["event_type"]["quote"] = "hail stones"
    rec["hail_size_in"] = {"value": 5.87, "quote": "between 5.51 and 5.87 inches"}
    assert validate_record(rec, text_dec, expected_id="SD-0044").valid is True
