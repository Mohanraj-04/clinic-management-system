from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.schemas.user import normalize_email


class UserLoginRequest(BaseModel):
    """Input payload for authenticating an existing user account."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "email": "elena.rostova@valoxis-demo.example",
                    "password": "DemoPassword123!",
                }
            ]
        },
    )

    email: EmailStr = Field(..., max_length=255)
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def _normalize_email_input(cls, value: object) -> object:
        if isinstance(value, str):
            return normalize_email(value)
        return value


class TokenResponse(BaseModel):
    """Bearer access token response returned after successful login."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
