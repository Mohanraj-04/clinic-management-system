from datetime import datetime
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    StringConstraints,
    model_validator,
)

from app.core.phone import SUPPORTED_COUNTRY_CODES
from app.models.clinic_membership import ClinicRole
from app.schemas.user import normalize_email

DEFAULT_CLINIC_TIMEZONE = "Asia/Kolkata"
SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
_AVAILABLE_TIMEZONES = available_timezones()


def normalize_slug(slug: str) -> str:
    """Normalize a clinic slug by trimming whitespace and lowercasing."""
    return slug.strip().lower()


def _strip_text(value: object) -> object:
    if isinstance(value, str):
        return value.strip()
    return value


def _normalize_slug_input(value: object) -> object:
    if isinstance(value, str):
        return normalize_slug(value)
    return value


def _normalize_optional_email(value: object) -> object:
    if isinstance(value, str):
        normalized = normalize_email(value)
        return normalized or None
    return value


def _normalize_optional_text(value: object) -> object:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return value


def _validate_iana_timezone(value: str) -> str:
    # Enforce exact IANA identifier casing cross-platform (macOS ZoneInfo is case-insensitive).
    if value not in _AVAILABLE_TIMEZONES:
        raise ValueError("Invalid IANA timezone identifier.")
    try:
        ZoneInfo(value)
    except ZoneInfoNotFoundError as exc:
        raise ValueError("Invalid IANA timezone identifier.") from exc
    return value


ClinicName = Annotated[
    str,
    BeforeValidator(_strip_text),
    StringConstraints(min_length=1, max_length=255),
]
ClinicSlug = Annotated[
    str,
    BeforeValidator(_normalize_slug_input),
    StringConstraints(min_length=2, max_length=100, pattern=SLUG_PATTERN),
]
ClinicEmail = Annotated[EmailStr, StringConstraints(max_length=255)]
OptionalClinicEmail = Annotated[
    ClinicEmail | None,
    BeforeValidator(_normalize_optional_email),
]
OptionalClinicPhone = Annotated[
    Annotated[str, StringConstraints(max_length=50)] | None,
    BeforeValidator(_normalize_optional_text),
]
OptionalClinicAddress = Annotated[
    Annotated[str, StringConstraints(max_length=2000)] | None,
    BeforeValidator(_normalize_optional_text),
]
def _normalize_optional_country_code(value: object) -> object:
    if isinstance(value, str):
        cleaned = value.strip().upper()
        return cleaned or None
    return value


def _validate_country_code(value: str) -> str:
    if value not in SUPPORTED_COUNTRY_CODES:
        raise ValueError(
            f"Unsupported default_country_code. Supported codes: {', '.join(sorted(SUPPORTED_COUNTRY_CODES))}."
        )
    return value


ClinicTimezone = Annotated[
    str,
    BeforeValidator(_strip_text),
    StringConstraints(min_length=1, max_length=64),
    AfterValidator(_validate_iana_timezone),
]
OptionalCountryCode = Annotated[
    Annotated[str, StringConstraints(min_length=2, max_length=2), AfterValidator(_validate_country_code)]
    | None,
    BeforeValidator(_normalize_optional_country_code),
]


class ClinicCreateRequest(BaseModel):
    """Input payload for creating a new clinic."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "name": "Oakridge Family Health",
                    "slug": "valoxis-oakridge",
                    "email": "frontdesk@oakridge-demo.example",
                    "phone": "+91 80 5550 0100",
                    "address": "42 Maple Crescent, Bengaluru 560038",
                    "timezone": "Asia/Kolkata",
                    "default_country_code": "IN",
                }
            ]
        },
    )

    name: ClinicName
    slug: ClinicSlug
    email: OptionalClinicEmail = None
    phone: OptionalClinicPhone = None
    address: OptionalClinicAddress = None
    timezone: ClinicTimezone = DEFAULT_CLINIC_TIMEZONE
    default_country_code: OptionalCountryCode = None


class ClinicUpdateRequest(BaseModel):
    """Input payload for partially updating an existing clinic."""

    model_config = ConfigDict(extra="forbid")

    name: ClinicName | None = None
    slug: ClinicSlug | None = None
    email: OptionalClinicEmail = None
    phone: OptionalClinicPhone = None
    address: OptionalClinicAddress = None
    timezone: ClinicTimezone | None = None
    default_country_code: OptionalCountryCode = None

    @model_validator(mode="after")
    def _validate_patch_fields(self) -> "ClinicUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update.")
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("name cannot be null.")
        if "slug" in self.model_fields_set and self.slug is None:
            raise ValueError("slug cannot be null.")
        if "timezone" in self.model_fields_set and self.timezone is None:
            raise ValueError("timezone cannot be null.")
        return self


class ClinicResponse(BaseModel):
    """Public clinic representation returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    slug: str
    email: str | None
    phone: str | None
    address: str | None
    timezone: str
    default_country_code: str | None = None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class UserClinicResponse(ClinicResponse):
    """Active clinic details paired with the authenticated user's membership."""

    membership_id: int
    role: ClinicRole
