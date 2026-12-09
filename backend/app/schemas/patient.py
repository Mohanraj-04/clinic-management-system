from datetime import date, datetime
import re
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    StringConstraints,
    model_validator,
)

from app.schemas.user import normalize_email

_PHONE_PATTERN = re.compile(r"^\+?[0-9][0-9\s\-().]*[0-9]$")


def _strip_text(value: object) -> object:
    if isinstance(value, str):
        return value.strip()
    return value


def _normalize_optional_email(value: object) -> object:
    if isinstance(value, str):
        normalized = normalize_email(value)
        return normalized or None
    return value


def _normalize_optional_phone(value: object) -> object:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return value


def _validate_phone_format(value: str) -> str:
    if not _PHONE_PATTERN.fullmatch(value):
        raise ValueError("Invalid phone number format.")
    digit_count = sum("0" <= ch <= "9" for ch in value)
    if digit_count < 7 or digit_count > 15:
        raise ValueError("Phone number must contain between 7 and 15 digits.")
    return value


def _validate_date_of_birth(value: date) -> date:
    if value < date(1900, 1, 1) or value > date.today():
        raise ValueError("date_of_birth must be between 1900-01-01 and today.")
    return value


PatientName = Annotated[
    str,
    BeforeValidator(_strip_text),
    StringConstraints(min_length=1, max_length=255),
]
PatientEmail = Annotated[EmailStr, StringConstraints(max_length=255)]
OptionalPatientEmail = Annotated[
    PatientEmail | None,
    BeforeValidator(_normalize_optional_email),
]
PatientPhone = Annotated[
    str,
    StringConstraints(max_length=50),
    AfterValidator(_validate_phone_format),
]
OptionalPatientPhone = Annotated[
    PatientPhone | None,
    BeforeValidator(_normalize_optional_phone),
]
PatientDOB = Annotated[date, AfterValidator(_validate_date_of_birth)]


class PatientCreateRequest(BaseModel):
    """Input payload for registering a patient within a clinic."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "full_name": "Aarav Kulkarni",
                    "email": "aarav.kulkarni@patient-demo.example",
                    "phone": "+91 98000 00101",
                    "date_of_birth": "1988-03-14",
                    "allow_shared_phone_create": False,
                }
            ]
        },
    )

    full_name: PatientName
    email: OptionalPatientEmail = None
    phone: OptionalPatientPhone = None
    date_of_birth: PatientDOB | None = None
    allow_shared_phone_create: bool = False


class PatientUpdateRequest(BaseModel):
    """Input payload for partially updating a clinic patient record."""

    model_config = ConfigDict(extra="forbid")

    full_name: PatientName | None = None
    email: OptionalPatientEmail = None
    phone: OptionalPatientPhone = None
    date_of_birth: PatientDOB | None = None
    allow_shared_phone_create: bool = False

    @model_validator(mode="after")
    def _validate_patch_fields(self) -> "PatientUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update.")
        if "full_name" in self.model_fields_set and self.full_name is None:
            raise ValueError("full_name cannot be null.")
        return self


class PatientResponse(BaseModel):
    """Public clinic-scoped patient representation returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    clinic_id: int
    full_name: str
    email: str | None
    phone: str | None
    date_of_birth: date | None
    is_active: bool
    shared_phone_authorized_by_user_id: int | None = None
    shared_phone_authorized_by_api_key_id: int | None = None
    shared_phone_authorized_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class PatientSearchResponse(BaseModel):
    """Paginated clinic-scoped patient search response."""

    items: list[PatientResponse]
    total: int
    limit: int
    offset: int
