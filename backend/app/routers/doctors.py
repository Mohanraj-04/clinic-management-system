from fastapi import APIRouter, Depends, HTTPException, Path, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.dependencies import get_current_clinic_membership, require_clinic_roles
from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.schemas.doctor import (
    DoctorCreateRequest,
    DoctorResponse,
    DoctorUpdateRequest,
)
from app.services.clinic_membership_service import InactiveClinicError
from app.services.doctor_service import (
    DoctorNotFoundError,
    DuplicateDoctorProfileError,
    InactiveDoctorError,
    InvalidDoctorMembershipError,
    create_doctor,
    deactivate_doctor,
    get_doctor,
    list_doctors,
    update_doctor,
)

router = APIRouter(
    prefix="/clinics/{clinic_id}/doctors",
    tags=["Doctors"],
)

_DOCTOR_ERROR_STATUS_MAP: dict[type[Exception], int] = {
    DoctorNotFoundError: status.HTTP_404_NOT_FOUND,
    InactiveClinicError: status.HTTP_403_FORBIDDEN,
    DuplicateDoctorProfileError: status.HTTP_409_CONFLICT,
    InvalidDoctorMembershipError: status.HTTP_409_CONFLICT,
    InactiveDoctorError: status.HTTP_409_CONFLICT,
}


def _raise_doctor_http_error(exc: Exception) -> None:
    status_code = _DOCTOR_ERROR_STATUS_MAP.get(type(exc))
    if status_code is None:
        raise exc
    raise HTTPException(status_code=status_code, detail=str(exc)) from exc


@router.post(
    "",
    response_model=DoctorResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_doctor_endpoint(
    payload: DoctorCreateRequest,
    membership: ClinicMembership = Depends(
        require_clinic_roles(ClinicRole.OWNER, ClinicRole.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> DoctorResponse:
    """Create a doctor profile for an active doctor membership (owner/admin)."""
    try:
        doctor = create_doctor(
            db,
            clinic_id=membership.clinic_id,
            payload=payload,
        )
    except (
        InactiveClinicError,
        InvalidDoctorMembershipError,
        DuplicateDoctorProfileError,
    ) as exc:
        _raise_doctor_http_error(exc)

    return DoctorResponse.from_doctor(doctor)


@router.get(
    "",
    response_model=list[DoctorResponse],
    status_code=status.HTTP_200_OK,
)
def list_doctors_endpoint(
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> list[DoctorResponse]:
    """List usable active doctors in the clinic (any active clinic member)."""
    doctors = list_doctors(db, clinic_id=membership.clinic_id)
    return [DoctorResponse.from_doctor(doctor) for doctor in doctors]


@router.get(
    "/{doctor_id}",
    response_model=DoctorResponse,
    status_code=status.HTTP_200_OK,
)
def get_doctor_endpoint(
    doctor_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> DoctorResponse:
    """Retrieve a clinic doctor profile by ID (any active clinic member)."""
    try:
        doctor = get_doctor(
            db,
            clinic_id=membership.clinic_id,
            doctor_id=doctor_id,
        )
    except DoctorNotFoundError as exc:
        _raise_doctor_http_error(exc)

    return DoctorResponse.from_doctor(doctor)


@router.patch(
    "/{doctor_id}",
    response_model=DoctorResponse,
    status_code=status.HTTP_200_OK,
)
def patch_doctor_endpoint(
    payload: DoctorUpdateRequest,
    doctor_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(
        require_clinic_roles(ClinicRole.OWNER, ClinicRole.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> DoctorResponse:
    """Update a clinic doctor profile (owner or admin only)."""
    try:
        doctor = update_doctor(
            db,
            clinic_id=membership.clinic_id,
            doctor_id=doctor_id,
            payload=payload,
        )
    except (
        DoctorNotFoundError,
        InactiveClinicError,
        InactiveDoctorError,
        InvalidDoctorMembershipError,
    ) as exc:
        _raise_doctor_http_error(exc)

    return DoctorResponse.from_doctor(doctor)


@router.post(
    "/{doctor_id}/deactivate",
    response_model=DoctorResponse,
    status_code=status.HTTP_200_OK,
)
def deactivate_doctor_endpoint(
    doctor_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(
        require_clinic_roles(ClinicRole.OWNER, ClinicRole.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> DoctorResponse:
    """Soft-deactivate a clinic doctor profile (owner or admin only)."""
    try:
        doctor = deactivate_doctor(
            db,
            clinic_id=membership.clinic_id,
            doctor_id=doctor_id,
        )
    except (DoctorNotFoundError, InactiveClinicError, InactiveDoctorError) as exc:
        _raise_doctor_http_error(exc)

    return DoctorResponse.from_doctor(doctor)
