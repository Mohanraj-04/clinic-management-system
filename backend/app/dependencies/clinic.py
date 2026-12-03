from collections.abc import Callable

from fastapi import Depends, HTTPException, Path, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.dependencies.auth import get_current_user
from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.models.user import User
from app.services.clinic_membership_service import (
    ClinicMembershipNotFoundError,
    InactiveClinicError,
    InactiveClinicMembershipError,
    get_active_clinic_membership,
)


def _normalize_role(role: ClinicRole | str) -> str:
    if not isinstance(role, str):
        raise ValueError(f"Invalid clinic role: {role!r}")
    return ClinicRole(role).value


def get_current_clinic_membership(
    clinic_id: int = Path(..., gt=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ClinicMembership:
    """Verify the authenticated user has an active membership in an active clinic."""
    try:
        return get_active_clinic_membership(
            db,
            user_id=current_user.id,
            clinic_id=clinic_id,
        )
    except (
        ClinicMembershipNotFoundError,
        InactiveClinicMembershipError,
        InactiveClinicError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


def require_clinic_roles(
    *allowed_roles: ClinicRole | str,
) -> Callable[..., ClinicMembership]:
    """Build a FastAPI dependency enforcing one of the allowed clinic roles."""
    if not allowed_roles:
        raise ValueError("At least one clinic role must be specified.")

    allowed_role_values = frozenset(_normalize_role(role) for role in allowed_roles)

    def _authorize_clinic_role(
        membership: ClinicMembership = Depends(get_current_clinic_membership),
    ) -> ClinicMembership:
        if membership.role not in allowed_role_values:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions for this clinic.",
            )
        return membership

    return _authorize_clinic_role
