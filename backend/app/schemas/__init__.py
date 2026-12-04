"""Pydantic schemas for request validation and response serialization."""

from app.schemas.appointment import (
    AppointmentCreateRequest,
    AppointmentListResponse,
    AppointmentResponse,
    AppointmentStatusUpdateRequest,
    AppointmentUpdateRequest,
)
from app.schemas.auth import TokenResponse, UserLoginRequest
from app.schemas.clinic import (
    ClinicCreateRequest,
    ClinicResponse,
    ClinicUpdateRequest,
)
from app.schemas.clinic_membership import (
    ClinicMemberAddRequest,
    ClinicMemberResponse,
    ClinicMemberRoleUpdateRequest,
    ClinicMemberUserSummary,
)
from app.schemas.doctor import (
    DoctorCreateRequest,
    DoctorResponse,
    DoctorUpdateRequest,
)
from app.schemas.doctor_schedule import (
    DoctorAvailabilityPeriodInput,
    DoctorAvailabilityPutRequest,
    DoctorAvailabilityResponse,
    DoctorTimeOffCreateRequest,
    DoctorTimeOffResponse,
)
from app.schemas.patient import (
    PatientCreateRequest,
    PatientResponse,
    PatientUpdateRequest,
)
from app.schemas.user import UserRegisterRequest, UserResponse

__all__ = [
    "AppointmentCreateRequest",
    "AppointmentListResponse",
    "AppointmentResponse",
    "AppointmentStatusUpdateRequest",
    "AppointmentUpdateRequest",
    "ClinicCreateRequest",
    "ClinicMemberAddRequest",
    "ClinicMemberResponse",
    "ClinicMemberRoleUpdateRequest",
    "ClinicMemberUserSummary",
    "ClinicResponse",
    "ClinicUpdateRequest",
    "DoctorAvailabilityPeriodInput",
    "DoctorAvailabilityPutRequest",
    "DoctorAvailabilityResponse",
    "DoctorCreateRequest",
    "DoctorResponse",
    "DoctorTimeOffCreateRequest",
    "DoctorTimeOffResponse",
    "DoctorUpdateRequest",
    "PatientCreateRequest",
    "PatientResponse",
    "PatientUpdateRequest",
    "TokenResponse",
    "UserLoginRequest",
    "UserRegisterRequest",
    "UserResponse",
]
