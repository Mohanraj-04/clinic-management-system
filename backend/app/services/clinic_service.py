from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.models.appointment import Appointment
from app.models.clinic import Clinic
from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.models.doctor_schedule import DoctorAvailability, DoctorTimeOff
from app.models.user import User
from app.schemas.clinic import (
    ClinicCreateRequest,
    ClinicUpdateRequest,
    normalize_slug,
)
from app.services.clinic_membership_service import (
    InactiveClinicError,
    is_mysql_deadlock_error,
)

_MAX_CLINIC_LOCK_RETRIES = 3


class DuplicateClinicSlugError(Exception):
    """Raised when attempting to use a clinic slug that already exists."""

    def __init__(self, slug: str) -> None:
        self.slug = slug
        super().__init__("A clinic with this slug already exists.")


class ClinicTimezoneChangeConflictError(Exception):
    """Raised when changing clinic timezone while schedules or appointments exist."""

    def __init__(self) -> None:
        super().__init__(
            "Cannot change clinic timezone while doctor availability, "
            "time-off, or appointment records exist for this clinic."
        )


def _slug_exists(
    db: Session,
    slug: str,
    *,
    exclude_clinic_id: int | None = None,
) -> bool:
    stmt = select(Clinic.id).where(Clinic.slug == slug)
    if exclude_clinic_id is not None:
        stmt = stmt.where(Clinic.id != exclude_clinic_id)
    return db.scalar(stmt) is not None


def create_clinic_with_owner(
    db: Session,
    *,
    owner: User,
    payload: ClinicCreateRequest,
) -> Clinic:
    """Create a clinic and its owner membership atomically in one transaction."""
    slug = normalize_slug(payload.slug)
    if _slug_exists(db, slug):
        raise DuplicateClinicSlugError(slug)

    clinic = Clinic(
        name=payload.name,
        slug=slug,
        email=str(payload.email) if payload.email is not None else None,
        phone=payload.phone,
        address=payload.address,
        timezone=payload.timezone,
        default_country_code=payload.default_country_code,
    )
    db.add(clinic)

    try:
        db.flush()
        membership = ClinicMembership(
            user_id=owner.id,
            clinic_id=clinic.id,
            role=ClinicRole.OWNER,
            is_active=True,
        )
        db.add(membership)
        db.commit()
    except IntegrityError:
        db.rollback()
        if _slug_exists(db, slug):
            raise DuplicateClinicSlugError(slug)
        raise
    except Exception:
        db.rollback()
        raise

    db.refresh(clinic)
    return clinic


def _clinic_has_schedule_or_appointment_records(
    db: Session,
    *,
    clinic_id: int,
) -> bool:
    """Current-read check for any availability, time-off, or appointment rows."""
    for model in (DoctorAvailability, DoctorTimeOff, Appointment):
        exists = db.scalar(
            select(model.id)
            .where(model.clinic_id == clinic_id)
            .limit(1)
            .with_for_update(read=True)
        )
        if exists is not None:
            return True
    return False


def update_clinic(
    db: Session,
    *,
    clinic: Clinic,
    payload: ClinicUpdateRequest,
) -> Clinic:
    """Apply validated partial updates to a clinic with InnoDB row locking."""
    clinic_id = clinic.id
    updates = payload.model_dump(exclude_unset=True)
    if "slug" in updates:
        updates["slug"] = normalize_slug(updates["slug"])
    if "email" in updates and updates["email"] is not None:
        updates["email"] = str(updates["email"])

    for attempt in range(1, _MAX_CLINIC_LOCK_RETRIES + 1):
        try:
            locked_clinic = db.scalar(
                select(Clinic)
                .where(Clinic.id == clinic_id)
                .execution_options(populate_existing=True)
                .with_for_update()
            )
            if locked_clinic is None or not locked_clinic.is_active:
                raise InactiveClinicError()

            if "slug" in updates:
                new_slug = updates["slug"]
                if new_slug != locked_clinic.slug and _slug_exists(
                    db,
                    new_slug,
                    exclude_clinic_id=locked_clinic.id,
                ):
                    raise DuplicateClinicSlugError(new_slug)

            if "timezone" in updates and updates["timezone"] != locked_clinic.timezone:
                if _clinic_has_schedule_or_appointment_records(
                    db, clinic_id=locked_clinic.id
                ):
                    raise ClinicTimezoneChangeConflictError()

            for field, value in updates.items():
                setattr(locked_clinic, field, value)

            db.commit()
            db.refresh(locked_clinic)
            return locked_clinic
        except OperationalError as exc:
            db.rollback()
            if is_mysql_deadlock_error(exc) and attempt < _MAX_CLINIC_LOCK_RETRIES:
                continue
            raise
        except IntegrityError:
            db.rollback()
            if "slug" in updates and _slug_exists(
                db,
                updates["slug"],
                exclude_clinic_id=clinic_id,
            ):
                raise DuplicateClinicSlugError(updates["slug"])
            raise
        except Exception:
            db.rollback()
            raise

    raise RuntimeError("Unreachable clinic update retry exit.")


def list_user_clinics(
    db: Session,
    *,
    user_id: int,
) -> list[ClinicMembership]:
    """List active clinic memberships (with loaded clinic) for a given user."""
    from sqlalchemy.orm import joinedload

    stmt = (
        select(ClinicMembership)
        .join(Clinic, ClinicMembership.clinic_id == Clinic.id)
        .options(joinedload(ClinicMembership.clinic))
        .where(
            ClinicMembership.user_id == user_id,
            ClinicMembership.is_active.is_(True),
            Clinic.is_active.is_(True),
        )
        .order_by(Clinic.id.asc())
    )
    return list(db.scalars(stmt).all())


def deactivate_clinic(db: Session, *, clinic: Clinic) -> Clinic:
    """Soft-deactivate a clinic without removing historical records."""
    clinic_id = clinic.id
    for attempt in range(1, _MAX_CLINIC_LOCK_RETRIES + 1):
        try:
            locked_clinic = db.scalar(
                select(Clinic)
                .where(Clinic.id == clinic_id)
                .execution_options(populate_existing=True)
                .with_for_update()
            )
            if locked_clinic is None or not locked_clinic.is_active:
                raise InactiveClinicError()

            locked_clinic.is_active = False
            db.commit()
            db.refresh(locked_clinic)
            return locked_clinic
        except OperationalError as exc:
            db.rollback()
            if is_mysql_deadlock_error(exc) and attempt < _MAX_CLINIC_LOCK_RETRIES:
                continue
            raise
        except Exception:
            db.rollback()
            raise

    raise RuntimeError("Unreachable clinic deactivation retry exit.")
