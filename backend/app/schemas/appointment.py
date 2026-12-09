from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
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

from app.models.appointment import (
    Appointment,
    AppointmentSource,
    AppointmentStatus,
    PaymentMode,
    PaymentStatus,
)
from app.schemas.patient import PatientName, PatientPhone


def _require_utc_datetime(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Datetime must include an explicit timezone offset.")
    return value.astimezone(timezone.utc)


def _normalize_optional_reason(value: object) -> object:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return value


def _quantize_fee(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


UtcAwareDatetime = Annotated[datetime, AfterValidator(_require_utc_datetime)]
FeeDecimal = Annotated[
    Decimal,
    Field(ge=Decimal("0.00"), max_digits=10, decimal_places=2),
    AfterValidator(_quantize_fee),
]
OptionalAppointmentReason = Annotated[
    Annotated[str, StringConstraints(max_length=500)] | None,
    BeforeValidator(_normalize_optional_reason),
]


def _validate_payment_consistency(
    payment_status: PaymentStatus,
    payment_mode: PaymentMode,
) -> None:
    if payment_status == PaymentStatus.UNPAID and payment_mode != PaymentMode.NONE:
        raise ValueError("Unpaid appointments must use payment_mode='none'.")
    if payment_status == PaymentStatus.PAID and payment_mode not in (
        PaymentMode.UPI,
        PaymentMode.CASH,
        PaymentMode.CARD,
    ):
        raise ValueError(
            "Paid appointments must specify a valid payment_mode ('upi', 'cash', or 'card')."
        )


class AppointmentCreateRequest(BaseModel):
    """Input payload for scheduling a new appointment within a clinic."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "patient_id": 1,
                    "doctor_id": 1,
                    "starts_at": "2027-01-04T04:30:00Z",
                    "ends_at": "2027-01-04T05:00:00Z",
                    "reason": "Annual wellness examination",
                    "source": "dashboard",
                    "fee_amount": "500.00",
                    "payment_status": "unpaid",
                    "payment_mode": "none",
                }
            ]
        },
    )

    patient_id: int = Field(..., gt=0)
    doctor_id: int = Field(..., gt=0)
    starts_at: UtcAwareDatetime
    ends_at: UtcAwareDatetime
    reason: OptionalAppointmentReason = None
    source: AppointmentSource = AppointmentSource.DASHBOARD
    fee_amount: FeeDecimal = Decimal("0.00")
    payment_status: PaymentStatus = PaymentStatus.UNPAID
    payment_mode: PaymentMode = PaymentMode.NONE

    @model_validator(mode="after")
    def _validate_window_and_payment(self) -> "AppointmentCreateRequest":
        if self.starts_at >= self.ends_at:
            raise ValueError("starts_at must be strictly before ends_at.")
        if self.starts_at <= datetime.now(timezone.utc):
            raise ValueError("starts_at must be in the future.")
        _validate_payment_consistency(self.payment_status, self.payment_mode)
        return self


class WalkInAppointmentCreateRequest(BaseModel):
    """Input payload for receptionist OPD walk-in quick booking with fee tracking."""

    model_config = ConfigDict(extra="forbid")

    patient_id: int | None = Field(default=None, gt=0)
    patient_full_name: PatientName | None = None
    patient_phone: PatientPhone | None = None
    allow_shared_phone_create: bool = False
    doctor_id: int = Field(..., gt=0)
    starts_at: UtcAwareDatetime
    ends_at: UtcAwareDatetime
    reason: OptionalAppointmentReason = None
    fee_amount: FeeDecimal = Decimal("0.00")
    payment_status: PaymentStatus = PaymentStatus.UNPAID
    payment_mode: PaymentMode = PaymentMode.NONE

    @model_validator(mode="after")
    def _validate_walk_in(self) -> "WalkInAppointmentCreateRequest":
        if self.patient_id is None and (
            not self.patient_full_name or not self.patient_phone
        ):
            raise ValueError(
                "Provide either patient_id or both patient_full_name and patient_phone."
            )
        if self.starts_at >= self.ends_at:
            raise ValueError("starts_at must be strictly before ends_at.")
        _validate_payment_consistency(self.payment_status, self.payment_mode)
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


class CollectPaymentRequest(BaseModel):
    """Input payload for manually recording appointment consultation fee payment."""

    model_config = ConfigDict(extra="forbid")

    fee_amount: FeeDecimal | None = None
    payment_mode: PaymentMode

    @model_validator(mode="after")
    def _validate_mode(self) -> "CollectPaymentRequest":
        if self.payment_mode not in (
            PaymentMode.UPI,
            PaymentMode.CASH,
            PaymentMode.CARD,
        ):
            raise ValueError(
                "payment_mode must be 'upi', 'cash', or 'card' when collecting payment."
            )
        return self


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
    token_number: int | None
    service_date: date | None
    source: AppointmentSource
    fee_amount: Decimal
    payment_status: PaymentStatus
    payment_mode: PaymentMode
    payment_collected_at: datetime | None
    payment_collected_by_user_id: int | None
    reason: str | None
    created_by_user_id: int | None
    created_by_api_key_id: int | None
    patient_name: str | None = None
    doctor_name: str | None = None
    doctor_specialty: str | None = None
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
        collected_at = appointment.payment_collected_at
        if collected_at is not None:
            collected_at = (
                collected_at.replace(tzinfo=timezone.utc)
                if collected_at.tzinfo is None
                else collected_at.astimezone(timezone.utc)
            )
        fee = Decimal(appointment.fee_amount).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        patient_name = (
            appointment.patient.full_name
            if getattr(appointment, "patient", None) is not None
            else None
        )
        doctor_obj = getattr(appointment, "doctor", None)
        doctor_membership = (
            getattr(doctor_obj, "membership", None) if doctor_obj is not None else None
        )
        doctor_user = (
            getattr(doctor_membership, "user", None)
            if doctor_membership is not None
            else None
        )
        doctor_name = doctor_user.full_name if doctor_user is not None else None
        doctor_specialty = doctor_obj.specialty if doctor_obj is not None else None
        return cls(
            id=appointment.id,
            clinic_id=appointment.clinic_id,
            patient_id=appointment.patient_id,
            doctor_id=appointment.doctor_id,
            starts_at=starts,
            ends_at=ends,
            status=AppointmentStatus(appointment.status),
            token_number=appointment.token_number,
            service_date=appointment.service_date,
            source=AppointmentSource(appointment.source),
            fee_amount=fee,
            payment_status=PaymentStatus(appointment.payment_status),
            payment_mode=PaymentMode(appointment.payment_mode),
            payment_collected_at=collected_at,
            payment_collected_by_user_id=appointment.payment_collected_by_user_id,
            reason=appointment.reason,
            created_by_user_id=appointment.created_by_user_id,
            created_by_api_key_id=appointment.created_by_api_key_id,
            patient_name=patient_name,
            doctor_name=doctor_name,
            doctor_specialty=doctor_specialty,
            created_at=appointment.created_at,
            updated_at=appointment.updated_at,
        )


class AppointmentListResponse(BaseModel):
    """Paginated list of clinic appointments."""

    items: list[AppointmentResponse]
    total: int
    limit: int
    offset: int


class QueuePatientSummary(BaseModel):
    """Patient identity snippet for receptionist OPD queue display."""

    id: int
    full_name: str
    phone: str | None


class QueueDoctorSummary(BaseModel):
    """Doctor metadata snippet for grouping the OPD queue."""

    id: int
    full_name: str
    specialty: str | None


class QueueItemResponse(BaseModel):
    """Single enriched row inside Today's Queue."""

    appointment: AppointmentResponse
    patient: QueuePatientSummary
    doctor: QueueDoctorSummary


class QueueDoctorGroupResponse(BaseModel):
    """Appointments grouped by doctor for the Today's Queue board."""

    doctor: QueueDoctorSummary
    items: list[QueueItemResponse]


class QueueSummaryMetrics(BaseModel):
    """Live OPD queue counts and collected fees for today."""

    total: int
    booked: int
    checked_in: int
    in_consultation: int
    completed: int
    cancelled: int
    no_show: int
    unpaid_count: int
    paid_count: int
    collected_fee_total: Decimal


class TodayQueueResponse(BaseModel):
    """Full response returned by GET /appointments/queue/today."""

    clinic_id: int
    clinic_timezone: str
    service_date: date
    summary: QueueSummaryMetrics
    groups: list[QueueDoctorGroupResponse]
    items: list[QueueItemResponse]
