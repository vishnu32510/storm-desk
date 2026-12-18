"""Strict Pydantic v2 schema for Storm Desk records matching ASSIGNMENT.pdf."""

from __future__ import annotations

import re
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

EVENT_TYPES: tuple[str, ...] = (
    "Avalanche",
    "Blizzard",
    "Coastal Flood",
    "Debris Flow",
    "Drought",
    "Dust Storm",
    "Excessive Heat",
    "Extreme Cold/Wind Chill",
    "Flash Flood",
    "Flood",
    "Hail",
    "Heat",
    "Heavy Rain",
    "Heavy Snow",
    "High Wind",
    "Ice Storm",
    "Lightning",
    "Rip Current",
    "Strong Wind",
    "Thunderstorm Wind",
    "Tornado",
    "Wildfire",
    "Winter Storm",
)

EventType = Literal[
    "Avalanche",
    "Blizzard",
    "Coastal Flood",
    "Debris Flow",
    "Drought",
    "Dust Storm",
    "Excessive Heat",
    "Extreme Cold/Wind Chill",
    "Flash Flood",
    "Flood",
    "Hail",
    "Heat",
    "Heavy Rain",
    "Heavy Snow",
    "High Wind",
    "Ice Storm",
    "Lightning",
    "Rip Current",
    "Strong Wind",
    "Thunderstorm Wind",
    "Tornado",
    "Wildfire",
    "Winter Storm",
]

TORNADO_RATINGS: tuple[str, ...] = ("EF0", "EF1", "EF2", "EF3", "EF4", "EF5")

TornadoRating = Literal["EF0", "EF1", "EF2", "EF3", "EF4", "EF5"]

DAMAGED_CATEGORIES: tuple[str, ...] = (
    "homes",
    "mobile homes",
    "businesses",
    "schools",
    "churches",
    "farm buildings",
    "vehicles",
    "trees",
    "power lines",
    "roads",
    "bridges",
    "crops",
    "boats",
    "other",
)

DamagedCategory = Literal[
    "homes",
    "mobile homes",
    "businesses",
    "schools",
    "churches",
    "farm buildings",
    "vehicles",
    "trees",
    "power lines",
    "roads",
    "bridges",
    "crops",
    "boats",
    "other",
]

T = TypeVar("T")


def _clean_number(value: int | float | None, decimals: int = 2) -> int | float | None:
    """Return an int when a float is a whole number, otherwise round to `decimals`."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid numeric value.")
    rounded = round(float(value), decimals)
    if rounded.is_integer():
        return int(rounded)
    return rounded


class QuotedField(BaseModel, Generic[T]):
    """A value/quote pair where both are null if the report is silent."""

    model_config = ConfigDict(extra="forbid")

    value: T | None = None
    quote: str | None = None

    @model_validator(mode="after")
    def _check_pair_consistency(self) -> QuotedField[T]:
        if self.value is None and self.quote is None:
            return self
        if self.value is None and self.quote is not None:
            raise ValueError("quote must be null when value is null.")
        if self.value is not None and (self.quote is None or not self.quote.strip()):
            raise ValueError("quote must be a non-empty verbatim substring when value is set.")
        return self


class EventTypeField(QuotedField[EventType]):
    pass


class NonNegIntField(QuotedField[int]):
    @field_validator("value", mode="before")
    @classmethod
    def _validate_int(cls, v: object) -> int | None:
        if v is None:
            return None
        if isinstance(v, bool):
            raise ValueError("Expected integer, got boolean.")
        if isinstance(v, float):
            if not v.is_integer():
                raise ValueError(f"Expected whole integer count, got {v}.")
            v = int(v)
        if not isinstance(v, int):
            raise ValueError(f"Expected integer count, got {type(v).__name__}.")
        if v < 0:
            raise ValueError(f"Count must be >= 0, got {v}.")
        return v


class PropertyDamageField(QuotedField[int | float]):
    @field_validator("value", mode="before")
    @classmethod
    def _validate_usd(cls, v: object) -> int | float | None:
        if v is None:
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"Expected numeric dollar amount, got {v!r}.")
        if v < 0:
            raise ValueError(f"property_damage_usd must be >= 0, got {v}.")
        return _clean_number(v, decimals=2)


class PositiveMeasureField(QuotedField[int | float]):
    @field_validator("value", mode="before")
    @classmethod
    def _validate_positive(cls, v: object) -> int | float | None:
        if v is None:
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"Expected numeric measurement, got {v!r}.")
        if v <= 0:
            raise ValueError(f"Measurement must be > 0, got {v}.")
        return _clean_number(v, decimals=2)


class TornadoRatingField(QuotedField[TornadoRating]):
    @field_validator("value", mode="before")
    @classmethod
    def _normalize_ef(cls, v: object) -> str | None:
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError(f"Expected EF0-EF5 string or null, got {v!r}.")
        cleaned = re.sub(r"\s+", "", v.upper()).replace("-", "")
        if cleaned == "EFU":
            raise ValueError(
                "EF-U (Unknown) is not in EF0-EF5; set both tornado_rating.value and quote to null."
            )
        if cleaned not in TORNADO_RATINGS:
            raise ValueError(f"Invalid tornado_rating {v!r}; must be one of {TORNADO_RATINGS} or null.")
        return cleaned


class DamagedItem(BaseModel):
    """A single damaged category paired with the exact supporting quote."""

    model_config = ConfigDict(extra="forbid")

    value: DamagedCategory
    quote: str = Field(min_length=1)

    @field_validator("quote")
    @classmethod
    def _non_blank_quote(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("damaged.quote must not be blank.")
        return v


class StormRecord(BaseModel):
    """Structured record for a single NOAA storm report (one line of records.jsonl)."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    event_type: EventTypeField
    deaths: NonNegIntField
    injuries: NonNegIntField
    property_damage_usd: PropertyDamageField
    hail_size_in: PositiveMeasureField
    wind_speed_mph: PositiveMeasureField
    tornado_rating: TornadoRatingField
    damaged: list[DamagedItem] = Field(default_factory=list)
    summary: str = Field(min_length=1)

    @field_validator("damaged")
    @classmethod
    def _dedupe_damaged(cls, items: list[DamagedItem]) -> list[DamagedItem]:
        seen: set[tuple[str, str]] = set()
        deduped: list[DamagedItem] = []
        for item in items:
            key = (item.value, item.quote)
            if key not in seen:
                seen.add(key)
                deduped.append(item)
        return deduped

    @field_validator("summary")
    @classmethod
    def _validate_summary(cls, v: str) -> str:
        cleaned = " ".join(v.strip().split())
        if not cleaned:
            raise ValueError("summary must not be empty.")
        words = cleaned.split()
        if len(words) > 30:
            raise ValueError(f"summary has {len(words)} words; maximum allowed is 30 words.")
        return cleaned


class BatchExtractionResponse(BaseModel):
    """Container for batched LLM structured extraction responses."""

    model_config = ConfigDict(extra="forbid")

    records: list[StormRecord]
