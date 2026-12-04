from datetime import datetime, timezone
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.models.appointment import Appointment, AppointmentStatus


def _require_utc_datetime(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Datetime must include an explicit timezone offset.")
    return value.astimezone(timezone.utc)


def _normalize_optional_reason(value: object) -> object:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return value


UtcAwareDatetime = Annotated[datetime, AfterValidator(_require_utc_datetime)]
OptionalAppointmentReason = Annotated[
    Annotated[str, StringConstraints(max_length=500)] | None,
    BeforeValidator(_normalize_optional_reason),
]


class AppointmentCreateRequest(BaseModel):
    """Input payload for scheduling a new appointment within a clinic."""

    model_config = ConfigDict(extra="forbid")

    patient_id: int = Field(..., gt=0)
    doctor_id: int = Field(..., gt=0)
    starts_at: UtcAwareDatetime
    ends_at: UtcAwareDatetime
    reason: OptionalAppointmentReason = None

    @model_validator(mode="after")
    def _validate_window(self) -> "AppointmentCreateRequest":
        if self.starts_at >= self.ends_at:
            raise ValueError("starts_at must be strictly before ends_at.")
        if self.starts_at <= datetime.now(timezone.utc):
            raise ValueError("starts_at must be in the future.")
        return self


class AppointmentUpdateRequest(BaseModel):
    """Input payload for rescheduling or updating reason on an appointment."""

    model_config = ConfigDict(extra="forbid")

    doctor_id: int | None = Field(default=None, gt=0)
    starts_at: UtcAwareDatetime | None = None
    ends_at: UtcAwareDatetime | None = None
    reason: OptionalAppointmentReason = None

    @model_validator(mode="after")
    def _validate_patch(self) -> "AppointmentUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update.")
        for non_null_field in ("doctor_id", "starts_at", "ends_at"):
            if (
                non_null_field in self.model_fields_set
                and getattr(self, non_null_field) is None
            ):
                raise ValueError(f"{non_null_field} cannot be null.")
        if self.starts_at is not None and self.ends_at is not None:
            if self.starts_at >= self.ends_at:
                raise ValueError("starts_at must be strictly before ends_at.")
        return self


class AppointmentStatusUpdateRequest(BaseModel):
    """Input payload for transitioning an appointment's status."""

    model_config = ConfigDict(extra="forbid")

    status: AppointmentStatus


class AppointmentResponse(BaseModel):
    """Public representation of a clinic appointment."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    clinic_id: int
    patient_id: int
    doctor_id: int
    starts_at: datetime
    ends_at: datetime
    status: AppointmentStatus
    reason: str | None
    created_by_user_id: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_appointment(cls, appointment: Appointment) -> "AppointmentResponse":
        """Normalize stored UTC datetimes consistently across MySQL and SQLite."""
        starts = (
            appointment.starts_at.replace(tzinfo=timezone.utc)
            if appointment.starts_at.tzinfo is None
            else appointment.starts_at.astimezone(timezone.utc)
        )
        ends = (
            appointment.ends_at.replace(tzinfo=timezone.utc)
            if appointment.ends_at.tzinfo is None
            else appointment.ends_at.astimezone(timezone.utc)
        )
        return cls(
            id=appointment.id,
            clinic_id=appointment.clinic_id,
            patient_id=appointment.patient_id,
            doctor_id=appointment.doctor_id,
            starts_at=starts,
            ends_at=ends,
            status=AppointmentStatus(appointment.status),
            reason=appointment.reason,
            created_by_user_id=appointment.created_by_user_id,
            created_at=appointment.created_at,
            updated_at=appointment.updated_at,
        )


class AppointmentListResponse(BaseModel):
    """Paginated list of clinic appointments."""

    items: list[AppointmentResponse]
    total: int
    limit: int
    offset: int
