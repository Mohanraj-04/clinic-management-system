from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


def normalize_email(email: str) -> str:
    """Normalize an email address by trimming whitespace and lowercasing."""
    return email.strip().lower()


class UserRegisterRequest(BaseModel):
    """Input payload for registering a new user account."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr = Field(..., max_length=255)
    full_name: str = Field(..., min_length=1, max_length=255)
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def _normalize_email_input(cls, value: object) -> object:
        if isinstance(value, str):
            return normalize_email(value)
        return value

    @field_validator("full_name", mode="before")
    @classmethod
    def _strip_full_name_input(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


class UserResponse(BaseModel):
    """Public user representation returned by the API without sensitive fields."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str
    is_active: bool
    created_at: datetime
    updated_at: datetime
