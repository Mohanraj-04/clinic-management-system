"""SQLAlchemy ORM models registered with Base.metadata."""

from app.models.api_key import ApiKey, ApiKeyScope, DEFAULT_INTEGRATION_SCOPES
from app.models.appointment import (
    Appointment,
    AppointmentSource,
    AppointmentStatus,
    PaymentMode,
    PaymentStatus,
)
from app.models.appointment_token_counter import AppointmentTokenCounter
from app.models.clinic import Clinic
from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.models.doctor import Doctor
from app.models.doctor_schedule import DoctorAvailability, DoctorTimeOff
from app.models.idempotency_key import IdempotencyKey
from app.models.patient import Patient
from app.models.patient_phone_lock import PatientPhoneLock
from app.models.payment_order import PaymentOrder, PaymentOrderStatus, PaymentWebhookEvent
from app.models.user import User

__all__ = [
    "ApiKey",
    "ApiKeyScope",
    "Appointment",
    "AppointmentSource",
    "AppointmentStatus",
    "AppointmentTokenCounter",
    "Clinic",
    "ClinicMembership",
    "ClinicRole",
    "DEFAULT_INTEGRATION_SCOPES",
    "Doctor",
    "DoctorAvailability",
    "DoctorTimeOff",
    "IdempotencyKey",
    "Patient",
    "PatientPhoneLock",
    "PaymentMode",
    "PaymentOrder",
    "PaymentOrderStatus",
    "PaymentStatus",
    "PaymentWebhookEvent",
    "User",
]
