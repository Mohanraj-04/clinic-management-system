from fastapi import APIRouter, Depends, HTTPException, Path, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.dependencies import get_current_clinic_membership, require_clinic_roles
from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.schemas.patient import (
    PatientCreateRequest,
    PatientResponse,
    PatientUpdateRequest,
)
from app.services.patient_service import (
    InactivePatientError,
    PatientNotFoundError,
    create_patient,
    deactivate_patient,
    get_patient,
    list_patients,
    update_patient,
)

router = APIRouter(
    prefix="/clinics/{clinic_id}/patients",
    tags=["Patients"],
)


def _raise_patient_http_error(exc: Exception) -> None:
    if isinstance(exc, PatientNotFoundError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    if isinstance(exc, InactivePatientError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    raise exc


@router.post(
    "",
    response_model=PatientResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_patient_endpoint(
    payload: PatientCreateRequest,
    membership: ClinicMembership = Depends(
        require_clinic_roles(
            ClinicRole.OWNER,
            ClinicRole.ADMIN,
            ClinicRole.RECEPTIONIST,
        )
    ),
    db: Session = Depends(get_db),
) -> PatientResponse:
    """Create a patient within the clinic (owner, admin, or receptionist)."""
    patient = create_patient(
        db,
        clinic_id=membership.clinic_id,
        payload=payload,
    )
    return PatientResponse.model_validate(patient)


@router.get(
    "",
    response_model=list[PatientResponse],
    status_code=status.HTTP_200_OK,
)
def list_patients_endpoint(
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> list[PatientResponse]:
    """List active patients in the clinic (any active clinic member)."""
    patients = list_patients(db, clinic_id=membership.clinic_id)
    return [PatientResponse.model_validate(patient) for patient in patients]


@router.get(
    "/{patient_id}",
    response_model=PatientResponse,
    status_code=status.HTTP_200_OK,
)
def get_patient_endpoint(
    patient_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> PatientResponse:
    """Retrieve a clinic patient by ID (any active clinic member)."""
    try:
        patient = get_patient(
            db,
            clinic_id=membership.clinic_id,
            patient_id=patient_id,
        )
    except PatientNotFoundError as exc:
        _raise_patient_http_error(exc)

    return PatientResponse.model_validate(patient)


@router.patch(
    "/{patient_id}",
    response_model=PatientResponse,
    status_code=status.HTTP_200_OK,
)
def patch_patient_endpoint(
    payload: PatientUpdateRequest,
    patient_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(
        require_clinic_roles(
            ClinicRole.OWNER,
            ClinicRole.ADMIN,
            ClinicRole.DOCTOR,
            ClinicRole.RECEPTIONIST,
        )
    ),
    db: Session = Depends(get_db),
) -> PatientResponse:
    """Update an active clinic patient record."""
    try:
        patient = update_patient(
            db,
            clinic_id=membership.clinic_id,
            patient_id=patient_id,
            payload=payload,
        )
    except (PatientNotFoundError, InactivePatientError) as exc:
        _raise_patient_http_error(exc)

    return PatientResponse.model_validate(patient)


@router.post(
    "/{patient_id}/deactivate",
    response_model=PatientResponse,
    status_code=status.HTTP_200_OK,
)
def deactivate_patient_endpoint(
    patient_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(
        require_clinic_roles(ClinicRole.OWNER, ClinicRole.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> PatientResponse:
    """Soft-deactivate a clinic patient record (owner or admin only)."""
    try:
        patient = deactivate_patient(
            db,
            clinic_id=membership.clinic_id,
            patient_id=patient_id,
        )
    except (PatientNotFoundError, InactivePatientError) as exc:
        _raise_patient_http_error(exc)

    return PatientResponse.model_validate(patient)
