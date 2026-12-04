from fastapi import APIRouter, Depends, HTTPException, Path, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.dependencies import get_current_clinic_membership
from app.models.clinic_membership import ClinicMembership
from app.schemas.doctor_schedule import (
    DoctorAvailabilityPutRequest,
    DoctorAvailabilityResponse,
    DoctorTimeOffCreateRequest,
    DoctorTimeOffResponse,
)
from app.services.clinic_membership_service import InactiveClinicError
from app.services.doctor_schedule_service import (
    SchedulePermissionError,
    TimeOffConflictError,
    TimeOffNotFoundError,
    create_doctor_time_off,
    deactivate_doctor_time_off,
    list_doctor_availability,
    list_doctor_time_off,
    replace_doctor_availability,
)
from app.services.doctor_service import (
    DoctorNotFoundError,
    InactiveDoctorError,
    InvalidDoctorMembershipError,
)

router = APIRouter(
    prefix="/clinics/{clinic_id}/doctors/{doctor_id}",
    tags=["Doctor Availability"],
)

_SCHEDULE_ERROR_STATUS_MAP: dict[type[Exception], int] = {
    DoctorNotFoundError: status.HTTP_404_NOT_FOUND,
    TimeOffNotFoundError: status.HTTP_404_NOT_FOUND,
    SchedulePermissionError: status.HTTP_403_FORBIDDEN,
    InactiveClinicError: status.HTTP_403_FORBIDDEN,
    InactiveDoctorError: status.HTTP_409_CONFLICT,
    InvalidDoctorMembershipError: status.HTTP_409_CONFLICT,
    TimeOffConflictError: status.HTTP_409_CONFLICT,
}


def _raise_schedule_http_error(exc: Exception) -> None:
    status_code = _SCHEDULE_ERROR_STATUS_MAP.get(type(exc))
    if status_code is None:
        raise exc
    raise HTTPException(status_code=status_code, detail=str(exc)) from exc


@router.get(
    "/availability",
    response_model=list[DoctorAvailabilityResponse],
    status_code=status.HTTP_200_OK,
)
def get_doctor_availability_endpoint(
    doctor_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> list[DoctorAvailabilityResponse]:
    """List recurring weekly availability periods for a clinic doctor."""
    try:
        entries = list_doctor_availability(
            db,
            clinic_id=membership.clinic_id,
            doctor_id=doctor_id,
        )
    except DoctorNotFoundError as exc:
        _raise_schedule_http_error(exc)

    return [DoctorAvailabilityResponse.model_validate(entry) for entry in entries]


@router.put(
    "/availability",
    response_model=list[DoctorAvailabilityResponse],
    status_code=status.HTTP_200_OK,
)
def put_doctor_availability_endpoint(
    payload: DoctorAvailabilityPutRequest,
    doctor_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> list[DoctorAvailabilityResponse]:
    """Replace recurring weekly availability (owner, admin, or the doctor)."""
    try:
        entries = replace_doctor_availability(
            db,
            actor_membership=membership,
            doctor_id=doctor_id,
            payload=payload,
        )
    except (
        DoctorNotFoundError,
        InactiveClinicError,
        InactiveDoctorError,
        InvalidDoctorMembershipError,
        SchedulePermissionError,
    ) as exc:
        _raise_schedule_http_error(exc)

    return [DoctorAvailabilityResponse.model_validate(entry) for entry in entries]


@router.post(
    "/time-off",
    response_model=DoctorTimeOffResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_doctor_time_off_endpoint(
    payload: DoctorTimeOffCreateRequest,
    doctor_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> DoctorTimeOffResponse:
    """Create a doctor time-off range (owner, admin, or the doctor)."""
    try:
        entry = create_doctor_time_off(
            db,
            actor_membership=membership,
            doctor_id=doctor_id,
            payload=payload,
        )
    except (
        DoctorNotFoundError,
        InactiveClinicError,
        InactiveDoctorError,
        InvalidDoctorMembershipError,
        SchedulePermissionError,
        TimeOffConflictError,
    ) as exc:
        _raise_schedule_http_error(exc)

    return DoctorTimeOffResponse.model_validate(entry)


@router.get(
    "/time-off",
    response_model=list[DoctorTimeOffResponse],
    status_code=status.HTTP_200_OK,
)
def get_doctor_time_off_endpoint(
    doctor_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> list[DoctorTimeOffResponse]:
    """List active time-off entries for a clinic doctor."""
    try:
        entries = list_doctor_time_off(
            db,
            clinic_id=membership.clinic_id,
            doctor_id=doctor_id,
        )
    except DoctorNotFoundError as exc:
        _raise_schedule_http_error(exc)

    return [DoctorTimeOffResponse.model_validate(entry) for entry in entries]


@router.delete(
    "/time-off/{time_off_id}",
    response_model=DoctorTimeOffResponse,
    status_code=status.HTTP_200_OK,
)
def delete_doctor_time_off_endpoint(
    doctor_id: int = Path(..., gt=0),
    time_off_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> DoctorTimeOffResponse:
    """Soft-deactivate a doctor time-off entry (owner, admin, or the doctor)."""
    try:
        entry = deactivate_doctor_time_off(
            db,
            actor_membership=membership,
            doctor_id=doctor_id,
            time_off_id=time_off_id,
        )
    except (
        DoctorNotFoundError,
        InactiveClinicError,
        InactiveDoctorError,
        InvalidDoctorMembershipError,
        SchedulePermissionError,
        TimeOffNotFoundError,
        TimeOffConflictError,
    ) as exc:
        _raise_schedule_http_error(exc)

    return DoctorTimeOffResponse.model_validate(entry)
