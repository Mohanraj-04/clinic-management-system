from collections.abc import Callable
from typing import TypeVar

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, joinedload

from app.models.clinic import Clinic
from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.models.user import User
from app.schemas.clinic_membership import (
    ClinicMemberAddRequest,
    ClinicMemberRoleUpdateRequest,
)
from app.schemas.user import normalize_email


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


class TargetUserNotFoundError(Exception):
    """Raised when the target user email does not correspond to a registered user."""

    def __init__(self) -> None:
        super().__init__("User not found.")


class InactiveTargetUserError(Exception):
    """Raised when attempting to add an inactive global user to a clinic."""

    def __init__(self) -> None:
        super().__init__("Cannot add an inactive user to a clinic.")


class DuplicateClinicMembershipError(Exception):
    """Raised when the user already has a membership record in the clinic."""

    def __init__(self) -> None:
        super().__init__("User is already a member of this clinic.")


class TargetMembershipNotFoundError(Exception):
    """Raised when a target membership ID does not exist in the specified clinic."""

    def __init__(self) -> None:
        super().__init__("Clinic membership not found.")


class MembershipPermissionError(Exception):
    """Raised when the acting member lacks permission for a membership mutation."""


class MembershipStateConflictError(Exception):
    """Raised when a membership state transition violates business invariants."""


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


def _membership_exists(db: Session, *, user_id: int, clinic_id: int) -> bool:
    stmt = select(ClinicMembership.id).where(
        ClinicMembership.user_id == user_id,
        ClinicMembership.clinic_id == clinic_id,
    )
    return db.scalar(stmt) is not None


def _lock_clinic_for_membership_write(db: Session, *, clinic_id: int) -> Clinic | None:
    """Acquire an InnoDB row lock on the parent clinic to serialize membership/owner writes."""
    return db.scalar(
        select(Clinic)
        .where(Clinic.id == clinic_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    )


_MYSQL_DEADLOCK_ERRNO = 1213
_POSTGRES_DEADLOCK_SQLSTATE = "40P01"
_MAX_MEMBERSHIP_LOCK_RETRIES = 3
_T = TypeVar("_T")


def is_mysql_deadlock_error(exc: OperationalError) -> bool:
    """Return True for MySQL/InnoDB ER_LOCK_DEADLOCK (1213) or PostgreSQL deadlock (40P01)."""
    orig = getattr(exc, "orig", None)
    args = getattr(orig, "args", ())
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    return (
        (bool(args) and args[0] == _MYSQL_DEADLOCK_ERRNO)
        or (getattr(orig, "errno", None) == _MYSQL_DEADLOCK_ERRNO)
        or (sqlstate == _POSTGRES_DEADLOCK_SQLSTATE)
    )


def _execute_membership_write(
    db: Session,
    operation: Callable[[], _T],
) -> _T:
    """Run a membership write transaction with bounded retries on MySQL deadlock (1213)."""
    for attempt in range(1, _MAX_MEMBERSHIP_LOCK_RETRIES + 1):
        try:
            return operation()
        except OperationalError as exc:
            db.rollback()
            if is_mysql_deadlock_error(exc) and attempt < _MAX_MEMBERSHIP_LOCK_RETRIES:
                continue
            raise
        except Exception:
            db.rollback()
            raise
    raise RuntimeError("Membership retry loop exited unexpectedly")


def lock_active_clinic_shared(db: Session, *, clinic_id: int) -> Clinic:
    """Acquire a shared current read lock on an active clinic (after Doctor lock)."""
    clinic = db.scalar(
        select(Clinic)
        .where(Clinic.id == clinic_id)
        .execution_options(populate_existing=True)
        .with_for_update(read=True)
    )
    if clinic is None or not clinic.is_active:
        raise InactiveClinicError()
    return clinic


def _get_locked_target_membership(
    db: Session,
    *,
    clinic_id: int,
    membership_id: int,
) -> ClinicMembership | None:
    stmt = (
        select(ClinicMembership)
        .where(
            ClinicMembership.id == membership_id,
            ClinicMembership.clinic_id == clinic_id,
        )
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    return db.scalar(stmt)


def _lock_clinic_and_actor(
    db: Session,
    *,
    clinic_id: int,
    actor_membership_id: int,
) -> ClinicMembership:
    """Lock the parent clinic and revalidate actor authorization with current reads."""
    clinic = _lock_clinic_for_membership_write(db, clinic_id=clinic_id)
    if clinic is None or not clinic.is_active:
        raise InactiveClinicError()

    actor = _get_locked_target_membership(
        db,
        clinic_id=clinic_id,
        membership_id=actor_membership_id,
    )
    if actor is None or not actor.is_active or actor.role not in (
        ClinicRole.OWNER,
        ClinicRole.ADMIN,
    ):
        raise MembershipPermissionError(
            "Insufficient permissions for this clinic."
        )

    actor_user = db.scalar(
        select(User)
        .where(User.id == actor.user_id)
        .execution_options(populate_existing=True)
        .with_for_update(read=True)
    )
    if actor_user is None or not actor_user.is_active:
        raise MembershipPermissionError("User account is inactive.")
    return actor


def _count_locked_active_owners(db: Session, *, clinic_id: int) -> int:
    stmt = (
        select(ClinicMembership.id)
        .where(
            ClinicMembership.clinic_id == clinic_id,
            ClinicMembership.role == ClinicRole.OWNER,
            ClinicMembership.is_active.is_(True),
        )
        .with_for_update()
    )
    return len(db.scalars(stmt).all())


def list_clinic_members(db: Session, *, clinic_id: int) -> list[ClinicMembership]:
    """Return active memberships for a clinic with public user summaries loaded."""
    stmt = (
        select(ClinicMembership)
        .options(joinedload(ClinicMembership.user))
        .where(
            ClinicMembership.clinic_id == clinic_id,
            ClinicMembership.is_active.is_(True),
        )
        .order_by(ClinicMembership.id.asc())
    )
    return list(db.scalars(stmt).all())


def add_clinic_member(
    db: Session,
    *,
    actor_membership: ClinicMembership,
    payload: ClinicMemberAddRequest,
) -> ClinicMembership:
    """Add an existing active user to the clinic with the requested role."""
    clinic_id = actor_membership.clinic_id
    actor_membership_id = actor_membership.id
    email = normalize_email(str(payload.email))
    requested_role = payload.role

    def _run() -> ClinicMembership:
        actor = _lock_clinic_and_actor(
            db,
            clinic_id=clinic_id,
            actor_membership_id=actor_membership_id,
        )
        if requested_role == ClinicRole.OWNER and actor.role != ClinicRole.OWNER:
            raise MembershipPermissionError(
                "Only clinic owners can assign the owner role."
            )

        target_user = db.scalar(
            select(User)
            .where(User.email == email)
            .execution_options(populate_existing=True)
            .with_for_update(read=True)
        )
        if target_user is None:
            raise TargetUserNotFoundError()
        if not target_user.is_active:
            raise InactiveTargetUserError()

        target_user_id = target_user.id

        if _membership_exists(
            db,
            user_id=target_user_id,
            clinic_id=clinic_id,
        ):
            raise DuplicateClinicMembershipError()

        membership = ClinicMembership(
            user_id=target_user_id,
            clinic_id=clinic_id,
            role=requested_role,
            is_active=True,
        )
        db.add(membership)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            if _membership_exists(
                db,
                user_id=target_user_id,
                clinic_id=clinic_id,
            ):
                raise DuplicateClinicMembershipError()
            raise
        return membership

    membership = _execute_membership_write(db, _run)
    db.refresh(membership)
    _ = membership.user
    return membership


def update_clinic_member_role(
    db: Session,
    *,
    actor_membership: ClinicMembership,
    target_membership_id: int,
    payload: ClinicMemberRoleUpdateRequest,
) -> ClinicMembership:
    """Change an active clinic member's role while enforcing ownership safeguards."""
    clinic_id = actor_membership.clinic_id
    actor_membership_id = actor_membership.id
    new_role = payload.role

    def _run() -> ClinicMembership:
        actor = _lock_clinic_and_actor(
            db,
            clinic_id=clinic_id,
            actor_membership_id=actor_membership_id,
        )

        target = _get_locked_target_membership(
            db,
            clinic_id=clinic_id,
            membership_id=target_membership_id,
        )
        if target is None:
            raise TargetMembershipNotFoundError()

        if target.id == actor.id:
            raise MembershipPermissionError("You cannot change your own clinic role.")

        if not target.is_active:
            raise MembershipStateConflictError(
                "Cannot change the role of an inactive membership."
            )

        if actor.role != ClinicRole.OWNER:
            if target.role == ClinicRole.OWNER:
                raise MembershipPermissionError(
                    "Only clinic owners can modify an owner's membership."
                )
            if new_role == ClinicRole.OWNER:
                raise MembershipPermissionError(
                    "Only clinic owners can assign the owner role."
                )

        if target.role == ClinicRole.OWNER and new_role != ClinicRole.OWNER:
            if _count_locked_active_owners(db, clinic_id=clinic_id) <= 1:
                raise MembershipStateConflictError(
                    "Cannot demote the last active owner of the clinic."
                )

        target.role = new_role
        db.commit()
        return target

    target = _execute_membership_write(db, _run)
    db.refresh(target)
    _ = target.user
    return target


def deactivate_clinic_member(
    db: Session,
    *,
    actor_membership: ClinicMembership,
    target_membership_id: int,
) -> ClinicMembership:
    """Deactivate a clinic membership while protecting ownership invariants."""
    clinic_id = actor_membership.clinic_id
    actor_membership_id = actor_membership.id

    def _run() -> ClinicMembership:
        actor = _lock_clinic_and_actor(
            db,
            clinic_id=clinic_id,
            actor_membership_id=actor_membership_id,
        )

        target = _get_locked_target_membership(
            db,
            clinic_id=clinic_id,
            membership_id=target_membership_id,
        )
        if target is None:
            raise TargetMembershipNotFoundError()

        if target.id == actor.id:
            raise MembershipPermissionError(
                "You cannot deactivate your own membership."
            )

        if actor.role != ClinicRole.OWNER and target.role == ClinicRole.OWNER:
            raise MembershipPermissionError(
                "Only clinic owners can modify an owner's membership."
            )

        if not target.is_active:
            raise MembershipStateConflictError(
                "Clinic membership is already inactive."
            )

        if target.role == ClinicRole.OWNER:
            if _count_locked_active_owners(db, clinic_id=clinic_id) <= 1:
                raise MembershipStateConflictError(
                    "Cannot deactivate the last active owner of the clinic."
                )

        target.is_active = False
        db.commit()
        return target

    target = _execute_membership_write(db, _run)
    db.refresh(target)
    _ = target.user
    return target
