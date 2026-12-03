from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.clinic import Clinic
from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.models.user import User
from app.schemas.clinic import (
    ClinicCreateRequest,
    ClinicUpdateRequest,
    normalize_slug,
)


class DuplicateClinicSlugError(Exception):
    """Raised when attempting to use a clinic slug that already exists."""

    def __init__(self, slug: str) -> None:
        self.slug = slug
        super().__init__("A clinic with this slug already exists.")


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


def update_clinic(
    db: Session,
    *,
    clinic: Clinic,
    payload: ClinicUpdateRequest,
) -> Clinic:
    """Apply validated partial updates to a clinic."""
    updates = payload.model_dump(exclude_unset=True)
    if "slug" in updates:
        new_slug = normalize_slug(updates["slug"])
        if new_slug != clinic.slug and _slug_exists(
            db,
            new_slug,
            exclude_clinic_id=clinic.id,
        ):
            raise DuplicateClinicSlugError(new_slug)
        updates["slug"] = new_slug

    if "email" in updates and updates["email"] is not None:
        updates["email"] = str(updates["email"])

    for field, value in updates.items():
        setattr(clinic, field, value)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if "slug" in updates and _slug_exists(
            db,
            updates["slug"],
            exclude_clinic_id=clinic.id,
        ):
            raise DuplicateClinicSlugError(updates["slug"])
        raise
    except Exception:
        db.rollback()
        raise

    db.refresh(clinic)
    return clinic


def deactivate_clinic(db: Session, *, clinic: Clinic) -> Clinic:
    """Soft-deactivate a clinic without removing historical records."""
    clinic.is_active = False
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(clinic)
    return clinic
