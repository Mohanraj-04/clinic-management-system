from datetime import date, datetime, timezone
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.api_key import ApiKey, ApiKeyScope
from app.models.appointment import AppointmentStatus, PaymentMode, PaymentStatus
from app.models.clinic import Clinic
from app.models.patient import Patient
from app.schemas.appointment import FeeDecimal, UtcAwareDatetime
from app.schemas.patient import PatientName, PatientPhone


class ApiKeyCreateRequest(BaseModel):
    """Input payload for generating a new clinic integration API key."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=120)
    scopes: list[ApiKeyScope] | None = None
    expires_at: UtcAwareDatetime | None = None


class ApiKeyMetadataResponse(BaseModel):
    """Non-secret metadata for a clinic API key."""

    id: int
    clinic_id: int
    name: str
    key_prefix: str
    scopes: list[str]
    is_active: bool
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime

    @classmethod
    def from_api_key(cls, key: ApiKey) -> "ApiKeyMetadataResponse":
        return cls(
            id=key.id,
            clinic_id=key.clinic_id,
            name=key.name,
            key_prefix=key.key_prefix,
            scopes=sorted(key.scope_set()),
            is_active=key.is_active,
            expires_at=key.expires_at,
            last_used_at=key.last_used_at,
            revoked_at=key.revoked_at,
            created_at=key.created_at,
        )


class ApiKeyCreateResponse(BaseModel):
    """Returned once upon key creation or rotation containing the raw key."""

    api_key: str
    key: ApiKeyMetadataResponse


class WebhookUpdateRequest(BaseModel):
    """Input payload for updating a clinic's outbound webhook configuration."""

    model_config = ConfigDict(extra="forbid")

    webhook_url: str | None = Field(default=None, max_length=500)
    webhook_enabled: bool = False
    rotate_secret: bool = False


class WebhookSettingsResponse(BaseModel):
    """Sanitized clinic webhook configuration (never exposes encrypted secrets)."""

    webhook_url: str | None
    webhook_enabled: bool
    has_secret: bool
    last_status_code: int | None
    last_error: str | None
    last_attempted_at: datetime | None
    last_succeeded_at: datetime | None
    generated_secret: str | None = None

    @classmethod
    def from_clinic(
        cls,
        clinic: Clinic,
        *,
        generated_secret: str | None = None,
    ) -> "WebhookSettingsResponse":
        return cls(
            webhook_url=clinic.webhook_url,
            webhook_enabled=clinic.webhook_enabled,
            has_secret=bool(clinic.webhook_secret_encrypted),
            last_status_code=clinic.webhook_last_status_code,
            last_error=clinic.webhook_last_error,
            last_attempted_at=clinic.webhook_last_attempted_at,
            last_succeeded_at=clinic.webhook_last_succeeded_at,
            generated_secret=generated_secret,
        )


class WebhookTestResponse(BaseModel):
    """Outcome summary returned after manually testing a clinic webhook."""

    event_id: str
    event: str
    ok: bool
    status_code: int | None
    error: str | None
    attempted_at: datetime


class ClinicIntegrationsOverviewResponse(BaseModel):
    """Combined API key metadata list and sanitized webhook status."""

    api_keys: list[ApiKeyMetadataResponse]
    webhook: WebhookSettingsResponse


class IntegrationPatientCreateRequest(BaseModel):
    """Minimal patient creation request via integration API."""

    model_config = ConfigDict(extra="forbid")

    full_name: PatientName
    phone: PatientPhone
    allow_shared_phone_create: bool = False


class IntegrationPatientResponse(BaseModel):
    """Minimized patient payload exposed over integration APIs."""

    id: int
    clinic_id: int
    full_name: str
    phone: str | None
    is_active: bool

    @classmethod
    def from_patient(cls, patient: Patient) -> "IntegrationPatientResponse":
        return cls(
            id=patient.id,
            clinic_id=patient.clinic_id,
            full_name=patient.full_name,
            phone=patient.phone,
            is_active=patient.is_active,
        )


class IntegrationPatientLookupResponse(BaseModel):
    """Clinic-scoped multi-candidate phone lookup response for integrations."""

    matches: list[IntegrationPatientResponse]


class IntegrationDoctorAvailabilityResponse(BaseModel):
    """Doctor availability summary & optional computed slots for integrations."""

    doctor_id: int
    doctor_name: str
    specialty: str | None
    consultation_duration_minutes: int
    clinic_timezone: str
    weekly_hours: list[dict[str, object]]
    time_off_dates: list[dict[str, object]]
    available_slots: list[dict[str, str]] | None = None


class IntegrationAppointmentCreateRequest(BaseModel):
    """Idempotent WhatsApp/n8n appointment booking payload."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "patient_id": 1,
                    "doctor_id": 1,
                    "starts_at": "2027-01-04T04:30:00Z",
                    "ends_at": "2027-01-04T05:00:00Z",
                    "reason": "WhatsApp follow-up consultation",
                    "fee_amount": "500.00",
                }
            ]
        },
    )

    patient_id: int = Field(..., gt=0)
    doctor_id: int = Field(..., gt=0)
    starts_at: UtcAwareDatetime
    ends_at: UtcAwareDatetime
    reason: str | None = Field(default=None, max_length=500)
    fee_amount: FeeDecimal = Decimal("0.00")

    @model_validator(mode="after")
    def _validate_times(self) -> "IntegrationAppointmentCreateRequest":
        if self.starts_at >= self.ends_at:
            raise ValueError("starts_at must be strictly before ends_at.")
        if self.starts_at <= datetime.now(timezone.utc):
            raise ValueError("starts_at must be in the future.")
        return self


class IntegrationAppointmentResponse(BaseModel):
    """Integration appointment view preserving token and normalized status."""

    id: int
    clinic_id: int
    patient_id: int
    patient_name: str
    patient_phone: str | None
    doctor_id: int
    doctor_name: str
    doctor_specialization: str | None
    starts_at: datetime
    ends_at: datetime
    service_date: date | None
    token_number: int | None
    status: AppointmentStatus
    source: str
    fee_amount: Decimal
    payment_status: PaymentStatus
    payment_mode: PaymentMode
    reason: str | None
