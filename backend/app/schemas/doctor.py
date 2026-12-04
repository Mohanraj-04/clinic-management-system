from datetime import datetime
from typing import Annotated

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.models.doctor import Doctor
from app.schemas.clinic_membership import ClinicMemberUserSummary


def _normalize_optional_specialty(value: object) -> object:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return value


OptionalDoctorSpecialty = Annotated[
    Annotated[str, StringConstraints(max_length=150)] | None,
    BeforeValidator(_normalize_optional_specialty),
]
ConsultationDuration = Annotated[int, Field(ge=5, le=480)]


class DoctorCreateRequest(BaseModel):
    """Input payload for creating a clinic doctor profile."""

    model_config = ConfigDict(extra="forbid")

    clinic_membership_id: int = Field(..., gt=0)
    specialty: OptionalDoctorSpecialty = None
    consultation_duration_minutes: ConsultationDuration = 30


class DoctorUpdateRequest(BaseModel):
    """Input payload for partially updating a clinic doctor profile."""

    model_config = ConfigDict(extra="forbid")

    specialty: OptionalDoctorSpecialty = None
    consultation_duration_minutes: ConsultationDuration | None = None

    @model_validator(mode="after")
    def _validate_patch_fields(self) -> "DoctorUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update.")
        if (
            "consultation_duration_minutes" in self.model_fields_set
            and self.consultation_duration_minutes is None
        ):
            raise ValueError("consultation_duration_minutes cannot be null.")
        return self


class DoctorResponse(BaseModel):
    """Public representation of a clinic-scoped doctor profile."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    clinic_id: int
    clinic_membership_id: int
    user_id: int
    specialty: str | None
    consultation_duration_minutes: int
    is_active: bool
    created_at: datetime
    updated_at: datetime
    user: ClinicMemberUserSummary

    @classmethod
    def from_doctor(cls, doctor: Doctor) -> "DoctorResponse":
        """Build a DoctorResponse from a Doctor ORM object with loaded membership/user."""
        return cls(
            id=doctor.id,
            clinic_id=doctor.clinic_id,
            clinic_membership_id=doctor.clinic_membership_id,
            user_id=doctor.membership.user_id,
            specialty=doctor.specialty,
            consultation_duration_minutes=doctor.consultation_duration_minutes,
            is_active=doctor.is_active,
            created_at=doctor.created_at,
            updated_at=doctor.updated_at,
            user=ClinicMemberUserSummary.model_validate(doctor.membership.user),
        )
