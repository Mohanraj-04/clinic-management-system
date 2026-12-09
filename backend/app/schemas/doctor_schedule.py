from collections import defaultdict
from datetime import date, datetime, time
from typing import Annotated

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)


def _normalize_optional_reason(value: object) -> object:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return value


OptionalTimeOffReason = Annotated[
    Annotated[str, StringConstraints(max_length=255)] | None,
    BeforeValidator(_normalize_optional_reason),
]


class DoctorAvailabilityPeriodInput(BaseModel):
    """Single recurring weekly working-hours period (clinic-local wall-clock time)."""

    model_config = ConfigDict(extra="forbid")

    day_of_week: int = Field(..., ge=0, le=6)
    start_time: time
    end_time: time
    is_active: bool = True

    @model_validator(mode="after")
    def _validate_times(self) -> "DoctorAvailabilityPeriodInput":
        if self.start_time.tzinfo is not None or self.end_time.tzinfo is not None:
            raise ValueError("Availability times must be naive local wall-clock times.")
        if self.start_time >= self.end_time:
            raise ValueError("start_time must be strictly before end_time.")
        return self


class DoctorAvailabilityPutRequest(BaseModel):
    """Full weekly recurring schedule replacement for a clinic doctor."""

    model_config = ConfigDict(extra="forbid")

    periods: list[DoctorAvailabilityPeriodInput] = Field(..., max_length=100)

    @model_validator(mode="after")
    def _validate_no_overlaps(self) -> "DoctorAvailabilityPutRequest":
        by_day: dict[int, list[DoctorAvailabilityPeriodInput]] = defaultdict(list)
        for period in self.periods:
            if period.is_active:
                by_day[period.day_of_week].append(period)

        for day, entries in by_day.items():
            ordered = sorted(entries, key=lambda item: (item.start_time, item.end_time))
            for idx in range(len(ordered) - 1):
                current = ordered[idx]
                nxt = ordered[idx + 1]
                if current.end_time > nxt.start_time:
                    raise ValueError(
                        f"Overlapping active availability periods on day_of_week={day}."
                    )
        return self


class DoctorAvailabilityResponse(BaseModel):
    """Public representation of a weekly availability period."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    clinic_id: int
    doctor_id: int
    day_of_week: int
    start_time: time
    end_time: time
    is_active: bool
    created_at: datetime
    updated_at: datetime


class DoctorTimeOffCreateRequest(BaseModel):
    """Input payload for creating a doctor leave/time-off range (clinic-local dates)."""

    model_config = ConfigDict(extra="forbid")

    start_date: date
    end_date: date
    reason: OptionalTimeOffReason = None

    @model_validator(mode="after")
    def _validate_dates(self) -> "DoctorTimeOffCreateRequest":
        if self.start_date > self.end_date:
            raise ValueError("start_date must be on or before end_date.")
        return self


class DoctorTimeOffResponse(BaseModel):
    """Public representation of a doctor time-off entry."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    clinic_id: int
    doctor_id: int
    start_date: date
    end_date: date
    reason: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
