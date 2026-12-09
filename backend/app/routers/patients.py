from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.dependencies import get_current_clinic_membership, require_clinic_roles
from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.schemas.patient import (
    PatientCreateRequest,
    PatientResponse,
    PatientSearchResponse,
    PatientUpdateRequest,
)
from app.services.clinic_membership_service import InactiveClinicError
from app.services.patient_service import (
    InactivePatientError,
    PatientNotFoundError,
    SharedPhoneConflictError,
    SharedPhonePermissionError,
    create_patient,
    deactivate_patient,
    get_patient,
    list_patients,
    list_patients_paginated,
    update_patient,
)

router = APIRouter(
    prefix="/clinics/{clinic_id}/patients",
    tags=["Patients"],
)


def _raise_patient_http_error(exc: Exception) -> None:
    if isinstance(exc, (InactiveClinicError, SharedPhonePermissionError)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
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
    if isinstance(exc, SharedPhoneConflictError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": exc.code,
                "message": exc.message,
                "candidates": [
                    {
                        "id": c.id,
                        "full_name": c.full_name,
                        "birth_year": c.birth_year,
                    }
                    for c in exc.candidates
                ],
            },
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
    try:
        patient = create_patient(
            db,
            clinic_id=membership.clinic_id,
            payload=payload,
            actor_user_id=membership.user_id,
        )
    except (InactiveClinicError, SharedPhoneConflictError) as exc:
        _raise_patient_http_error(exc)
    return PatientResponse.model_validate(patient)


@router.get(
    "/search",
    response_model=PatientSearchResponse,
    status_code=status.HTTP_200_OK,
)
def search_patients_endpoint(
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> PatientSearchResponse:
    """Paginated clinic-scoped search across active patient records."""
    items, total = list_patients_paginated(
        db,
        clinic_id=membership.clinic_id,
        q=q,
        limit=limit,
        offset=offset,
    )
    return PatientSearchResponse(
        items=[PatientResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "",
    response_model=list[PatientResponse],
    status_code=status.HTTP_200_OK,
)
def list_patients_endpoint(
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> list[PatientResponse]:
    """List active patients in the clinic (legacy array response preserved)."""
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
            actor_membership=membership,
        )
    except (
        InactiveClinicError,
        PatientNotFoundError,
        InactivePatientError,
        SharedPhoneConflictError,
        SharedPhonePermissionError,
    ) as exc:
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
    except (InactiveClinicError, PatientNotFoundError, InactivePatientError) as exc:
        _raise_patient_http_error(exc)

    return PatientResponse.model_validate(patient)
