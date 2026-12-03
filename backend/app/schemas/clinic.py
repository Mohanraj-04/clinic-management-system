from datetime import datetime
from typing import Annotated

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    StringConstraints,
    model_validator,
)

from app.schemas.user import normalize_email

SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"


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
        return normalize_email(value)
    return value


def _normalize_optional_text(value: object) -> object:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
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


class ClinicCreateRequest(BaseModel):
    """Input payload for creating a new clinic."""

    model_config = ConfigDict(extra="forbid")

    name: ClinicName
    slug: ClinicSlug
    email: OptionalClinicEmail = None
    phone: OptionalClinicPhone = None
    address: OptionalClinicAddress = None


class ClinicUpdateRequest(BaseModel):
    """Input payload for partially updating an existing clinic."""

    model_config = ConfigDict(extra="forbid")

    name: ClinicName | None = None
    slug: ClinicSlug | None = None
    email: OptionalClinicEmail = None
    phone: OptionalClinicPhone = None
    address: OptionalClinicAddress = None

    @model_validator(mode="after")
    def _validate_patch_fields(self) -> "ClinicUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update.")
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("name cannot be null.")
        if "slug" in self.model_fields_set and self.slug is None:
            raise ValueError("slug cannot be null.")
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
    is_active: bool
    created_at: datetime
    updated_at: datetime
