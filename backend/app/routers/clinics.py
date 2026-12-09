from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.dependencies import (
    get_current_clinic_membership,
    get_current_user,
    require_clinic_roles,
)
from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.models.user import User
from app.schemas.clinic import (
    ClinicCreateRequest,
    ClinicResponse,
    ClinicUpdateRequest,
    UserClinicResponse,
)
from app.services.clinic_membership_service import InactiveClinicError
from app.services.clinic_service import (
    ClinicTimezoneChangeConflictError,
    DuplicateClinicSlugError,
    create_clinic_with_owner,
    deactivate_clinic,
    list_user_clinics,
    update_clinic,
)

router = APIRouter(prefix="/clinics", tags=["Clinics"])


@router.get(
    "",
    response_model=list[UserClinicResponse],
    status_code=status.HTTP_200_OK,
)
def list_my_clinics(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[UserClinicResponse]:
    """List active clinics where the authenticated user holds an active membership."""
    memberships = list_user_clinics(db, user_id=current_user.id)
    return [
        UserClinicResponse(
            id=membership.clinic.id,
            name=membership.clinic.name,
            slug=membership.clinic.slug,
            email=membership.clinic.email,
            phone=membership.clinic.phone,
            address=membership.clinic.address,
            timezone=membership.clinic.timezone,
            default_country_code=membership.clinic.default_country_code,
            is_active=membership.clinic.is_active,
            created_at=membership.clinic.created_at,
            updated_at=membership.clinic.updated_at,
            membership_id=membership.id,
            role=ClinicRole(membership.role),
        )
        for membership in memberships
    ]


@router.post(
    "",
    response_model=ClinicResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_clinic(
    payload: ClinicCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ClinicResponse:
    """Create a new clinic and assign the authenticated creator as owner."""
    try:
        clinic = create_clinic_with_owner(
            db,
            owner=current_user,
            payload=payload,
        )
    except DuplicateClinicSlugError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    return ClinicResponse.model_validate(clinic)


@router.get(
    "/{clinic_id}",
    response_model=ClinicResponse,
    status_code=status.HTTP_200_OK,
)
def get_clinic(
    membership: ClinicMembership = Depends(get_current_clinic_membership),
) -> ClinicResponse:
    """Return details for an active clinic where the user has an active membership."""
    return ClinicResponse.model_validate(membership.clinic)


@router.patch(
    "/{clinic_id}",
    response_model=ClinicResponse,
    status_code=status.HTTP_200_OK,
)
def patch_clinic(
    payload: ClinicUpdateRequest,
    membership: ClinicMembership = Depends(
        require_clinic_roles(ClinicRole.OWNER, ClinicRole.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> ClinicResponse:
    """Update clinic details (owner or admin only)."""
    try:
        updated = update_clinic(
            db,
            clinic=membership.clinic,
            payload=payload,
        )
    except (DuplicateClinicSlugError, ClinicTimezoneChangeConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except InactiveClinicError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc

    return ClinicResponse.model_validate(updated)


@router.post(
    "/{clinic_id}/deactivate",
    response_model=ClinicResponse,
    status_code=status.HTTP_200_OK,
)
def deactivate_clinic_endpoint(
    membership: ClinicMembership = Depends(require_clinic_roles(ClinicRole.OWNER)),
    db: Session = Depends(get_db),
) -> ClinicResponse:
    """Soft-deactivate a clinic (owner only)."""
    deactivated = deactivate_clinic(db, clinic=membership.clinic)
    return ClinicResponse.model_validate(deactivated)
