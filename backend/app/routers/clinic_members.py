from fastapi import APIRouter, Depends, HTTPException, Path, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.dependencies import get_current_clinic_membership, require_clinic_roles
from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.schemas.clinic_membership import (
    ClinicMemberAddRequest,
    ClinicMemberResponse,
    ClinicMemberRoleUpdateRequest,
)
from app.services.clinic_membership_service import (
    DuplicateClinicMembershipError,
    InactiveClinicError,
    InactiveTargetUserError,
    MembershipPermissionError,
    MembershipStateConflictError,
    TargetMembershipNotFoundError,
    TargetUserNotFoundError,
    add_clinic_member,
    deactivate_clinic_member,
    list_clinic_members,
    update_clinic_member_role,
)

router = APIRouter(
    prefix="/clinics/{clinic_id}/members",
    tags=["Clinic Members"],
)

_MEMBERSHIP_ERROR_STATUS_MAP: dict[type[Exception], int] = {
    TargetUserNotFoundError: status.HTTP_404_NOT_FOUND,
    TargetMembershipNotFoundError: status.HTTP_404_NOT_FOUND,
    InactiveClinicError: status.HTTP_403_FORBIDDEN,
    MembershipPermissionError: status.HTTP_403_FORBIDDEN,
    InactiveTargetUserError: status.HTTP_409_CONFLICT,
    DuplicateClinicMembershipError: status.HTTP_409_CONFLICT,
    MembershipStateConflictError: status.HTTP_409_CONFLICT,
}


def _raise_membership_http_error(exc: Exception) -> None:
    status_code = _MEMBERSHIP_ERROR_STATUS_MAP.get(type(exc))
    if status_code is None:
        raise exc
    raise HTTPException(status_code=status_code, detail=str(exc)) from exc


@router.get(
    "",
    response_model=list[ClinicMemberResponse],
    status_code=status.HTTP_200_OK,
)
def get_clinic_members(
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> list[ClinicMemberResponse]:
    """List active memberships for the clinic (active clinic members only)."""
    members = list_clinic_members(db, clinic_id=membership.clinic_id)
    return [ClinicMemberResponse.model_validate(member) for member in members]


@router.post(
    "",
    response_model=ClinicMemberResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_clinic_member(
    payload: ClinicMemberAddRequest,
    membership: ClinicMembership = Depends(
        require_clinic_roles(ClinicRole.OWNER, ClinicRole.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> ClinicMemberResponse:
    """Add an existing registered user to the clinic (owner or admin only)."""
    try:
        created = add_clinic_member(
            db,
            actor_membership=membership,
            payload=payload,
        )
    except (
        InactiveClinicError,
        MembershipPermissionError,
        TargetUserNotFoundError,
        InactiveTargetUserError,
        DuplicateClinicMembershipError,
    ) as exc:
        _raise_membership_http_error(exc)

    return ClinicMemberResponse.model_validate(created)


@router.patch(
    "/{membership_id}",
    response_model=ClinicMemberResponse,
    status_code=status.HTTP_200_OK,
)
def patch_clinic_member_role(
    payload: ClinicMemberRoleUpdateRequest,
    membership_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(
        require_clinic_roles(ClinicRole.OWNER, ClinicRole.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> ClinicMemberResponse:
    """Update an active clinic member's role with ownership safeguards."""
    try:
        updated = update_clinic_member_role(
            db,
            actor_membership=membership,
            target_membership_id=membership_id,
            payload=payload,
        )
    except (
        InactiveClinicError,
        TargetMembershipNotFoundError,
        MembershipPermissionError,
        MembershipStateConflictError,
    ) as exc:
        _raise_membership_http_error(exc)

    return ClinicMemberResponse.model_validate(updated)


@router.post(
    "/{membership_id}/deactivate",
    response_model=ClinicMemberResponse,
    status_code=status.HTTP_200_OK,
)
def deactivate_clinic_member_endpoint(
    membership_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(
        require_clinic_roles(ClinicRole.OWNER, ClinicRole.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> ClinicMemberResponse:
    """Deactivate a clinic membership while preserving ownership safeguards."""
    try:
        deactivated = deactivate_clinic_member(
            db,
            actor_membership=membership,
            target_membership_id=membership_id,
        )
    except (
        InactiveClinicError,
        TargetMembershipNotFoundError,
        MembershipPermissionError,
        MembershipStateConflictError,
    ) as exc:
        _raise_membership_http_error(exc)

    return ClinicMemberResponse.model_validate(deactivated)
