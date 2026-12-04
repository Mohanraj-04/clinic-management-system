from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.dependencies import get_current_clinic_membership, require_clinic_roles
from app.models.appointment import AppointmentStatus
from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.schemas.appointment import (
    AppointmentCreateRequest,
    AppointmentListResponse,
    AppointmentResponse,
    AppointmentStatusUpdateRequest,
    AppointmentUpdateRequest,
)
from app.services.appointment_service import (
    AppointmentConflictError,
    AppointmentNotFoundError,
    AppointmentPermissionError,
    AppointmentStateError,
    cancel_appointment,
    create_appointment,
    get_appointment,
    list_appointments,
    update_appointment,
    update_appointment_status,
)
from app.services.clinic_membership_service import InactiveClinicError
from app.services.doctor_service import (
    DoctorNotFoundError,
    InactiveDoctorError,
    InvalidDoctorMembershipError,
)
from app.services.patient_service import InactivePatientError, PatientNotFoundError

router = APIRouter(
    prefix="/clinics/{clinic_id}/appointments",
    tags=["Appointments"],
)

_APPOINTMENT_ERROR_STATUS_MAP: dict[type[Exception], int] = {
    AppointmentNotFoundError: status.HTTP_404_NOT_FOUND,
    PatientNotFoundError: status.HTTP_404_NOT_FOUND,
    DoctorNotFoundError: status.HTTP_404_NOT_FOUND,
    AppointmentPermissionError: status.HTTP_403_FORBIDDEN,
    InactiveClinicError: status.HTTP_403_FORBIDDEN,
    AppointmentConflictError: status.HTTP_409_CONFLICT,
    AppointmentStateError: status.HTTP_409_CONFLICT,
    InactivePatientError: status.HTTP_409_CONFLICT,
    InactiveDoctorError: status.HTTP_409_CONFLICT,
    InvalidDoctorMembershipError: status.HTTP_409_CONFLICT,
}


def _raise_appointment_http_error(exc: Exception) -> None:
    status_code = _APPOINTMENT_ERROR_STATUS_MAP.get(type(exc))
    if status_code is None:
        raise exc
    raise HTTPException(status_code=status_code, detail=str(exc)) from exc


@router.post(
    "",
    response_model=AppointmentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_appointment_endpoint(
    payload: AppointmentCreateRequest,
    membership: ClinicMembership = Depends(
        require_clinic_roles(
            ClinicRole.OWNER,
            ClinicRole.ADMIN,
            ClinicRole.RECEPTIONIST,
        )
    ),
    db: Session = Depends(get_db),
) -> AppointmentResponse:
    """Book a clinic appointment (owner, admin, or receptionist)."""
    try:
        appointment = create_appointment(
            db,
            actor_membership=membership,
            payload=payload,
        )
    except (
        PatientNotFoundError,
        DoctorNotFoundError,
        InactiveClinicError,
        InactivePatientError,
        InactiveDoctorError,
        InvalidDoctorMembershipError,
        AppointmentConflictError,
        AppointmentStateError,
    ) as exc:
        _raise_appointment_http_error(exc)

    return AppointmentResponse.from_appointment(appointment)


@router.get(
    "",
    response_model=AppointmentListResponse,
    status_code=status.HTTP_200_OK,
)
def list_appointments_endpoint(
    appointment_date: date | None = Query(default=None, alias="date"),
    doctor_id: int | None = Query(default=None, gt=0),
    patient_id: int | None = Query(default=None, gt=0),
    appointment_status: AppointmentStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> AppointmentListResponse:
    """List clinic appointments with optional date, doctor, patient, and status filters."""
    items, total = list_appointments(
        db,
        clinic_id=membership.clinic_id,
        appointment_date=appointment_date,
        doctor_id=doctor_id,
        patient_id=patient_id,
        status=appointment_status,
        limit=limit,
        offset=offset,
    )
    return AppointmentListResponse(
        items=[AppointmentResponse.from_appointment(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{appointment_id}",
    response_model=AppointmentResponse,
    status_code=status.HTTP_200_OK,
)
def get_appointment_endpoint(
    appointment_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> AppointmentResponse:
    """Retrieve a single clinic appointment by ID (any active clinic member)."""
    try:
        appointment = get_appointment(
            db,
            clinic_id=membership.clinic_id,
            appointment_id=appointment_id,
        )
    except AppointmentNotFoundError as exc:
        _raise_appointment_http_error(exc)

    return AppointmentResponse.from_appointment(appointment)


@router.patch(
    "/{appointment_id}",
    response_model=AppointmentResponse,
    status_code=status.HTTP_200_OK,
)
def patch_appointment_endpoint(
    payload: AppointmentUpdateRequest,
    appointment_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(
        require_clinic_roles(
            ClinicRole.OWNER,
            ClinicRole.ADMIN,
            ClinicRole.RECEPTIONIST,
        )
    ),
    db: Session = Depends(get_db),
) -> AppointmentResponse:
    """Reschedule or update reason for an active appointment."""
    try:
        appointment = update_appointment(
            db,
            actor_membership=membership,
            appointment_id=appointment_id,
            payload=payload,
        )
    except (
        AppointmentNotFoundError,
        DoctorNotFoundError,
        InactiveClinicError,
        InactiveDoctorError,
        InvalidDoctorMembershipError,
        AppointmentConflictError,
        AppointmentStateError,
    ) as exc:
        _raise_appointment_http_error(exc)

    return AppointmentResponse.from_appointment(appointment)


@router.post(
    "/{appointment_id}/cancel",
    response_model=AppointmentResponse,
    status_code=status.HTTP_200_OK,
)
def cancel_appointment_endpoint(
    appointment_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> AppointmentResponse:
    """Cancel an appointment and release its time slot."""
    try:
        appointment = cancel_appointment(
            db,
            actor_membership=membership,
            appointment_id=appointment_id,
        )
    except (
        AppointmentNotFoundError,
        AppointmentPermissionError,
        InactiveClinicError,
        AppointmentStateError,
    ) as exc:
        _raise_appointment_http_error(exc)

    return AppointmentResponse.from_appointment(appointment)


@router.post(
    "/{appointment_id}/status",
    response_model=AppointmentResponse,
    status_code=status.HTTP_200_OK,
)
def update_appointment_status_endpoint(
    payload: AppointmentStatusUpdateRequest,
    appointment_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> AppointmentResponse:
    """Transition an appointment's status."""
    try:
        appointment = update_appointment_status(
            db,
            actor_membership=membership,
            appointment_id=appointment_id,
            payload=payload,
        )
    except (
        AppointmentNotFoundError,
        AppointmentPermissionError,
        InactiveClinicError,
        AppointmentStateError,
    ) as exc:
        _raise_appointment_http_error(exc)

    return AppointmentResponse.from_appointment(appointment)
