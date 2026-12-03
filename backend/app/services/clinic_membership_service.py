from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models.clinic_membership import ClinicMembership


class ClinicMembershipNotFoundError(Exception):
    """Raised when a user does not have a membership in the requested clinic."""

    def __init__(self) -> None:
        super().__init__("You do not have access to this clinic.")


class InactiveClinicMembershipError(Exception):
    """Raised when a user's membership in the requested clinic is inactive."""

    def __init__(self) -> None:
        super().__init__("Your clinic membership is inactive.")


class InactiveClinicError(Exception):
    """Raised when the requested clinic itself is inactive."""

    def __init__(self) -> None:
        super().__init__("This clinic is inactive.")


def get_clinic_membership(
    db: Session,
    *,
    user_id: int,
    clinic_id: int,
) -> ClinicMembership | None:
    """Retrieve a user's membership for a clinic (active or inactive), or None."""
    stmt = (
        select(ClinicMembership)
        .options(joinedload(ClinicMembership.clinic))
        .where(
            ClinicMembership.user_id == user_id,
            ClinicMembership.clinic_id == clinic_id,
        )
    )
    return db.scalar(stmt)


def get_active_clinic_membership(
    db: Session,
    *,
    user_id: int,
    clinic_id: int,
) -> ClinicMembership:
    """Retrieve a membership and verify both membership and clinic are active."""
    membership = get_clinic_membership(db, user_id=user_id, clinic_id=clinic_id)
    if membership is None:
        raise ClinicMembershipNotFoundError()
    if not membership.is_active:
        raise InactiveClinicMembershipError()
    if membership.clinic is None or not membership.clinic.is_active:
        raise InactiveClinicError()
    return membership
