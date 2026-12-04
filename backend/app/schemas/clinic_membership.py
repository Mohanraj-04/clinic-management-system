from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, EmailStr, Field

from app.models.clinic_membership import ClinicRole
from app.schemas.user import normalize_email


def _normalize_email_input(value: object) -> object:
    if isinstance(value, str):
        return normalize_email(value)
    return value


NormalizedEmail = Annotated[EmailStr, BeforeValidator(_normalize_email_input)]


class ClinicMemberAddRequest(BaseModel):
    """Input payload for adding an existing registered user to a clinic."""

    model_config = ConfigDict(extra="forbid")

    email: NormalizedEmail = Field(..., max_length=255)
    role: ClinicRole


class ClinicMemberRoleUpdateRequest(BaseModel):
    """Input payload for updating an active clinic member's role."""

    model_config = ConfigDict(extra="forbid")

    role: ClinicRole


class ClinicMemberUserSummary(BaseModel):
    """Public user identity fields exposed within clinic membership listings."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str
    is_active: bool


class ClinicMemberResponse(BaseModel):
    """Public representation of a clinic membership and its associated user."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    clinic_id: int
    user_id: int
    role: ClinicRole
    is_active: bool
    created_at: datetime
    updated_at: datetime
    user: ClinicMemberUserSummary
