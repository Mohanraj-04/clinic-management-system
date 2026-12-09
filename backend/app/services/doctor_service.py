from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.models.doctor import Doctor
from app.models.user import User
from app.schemas.doctor import DoctorCreateRequest, DoctorUpdateRequest
from app.services.clinic_membership_service import (
    InactiveClinicError,
    lock_active_clinic_shared,
)


class DoctorNotFoundError(Exception):
    """Raised when a doctor profile does not exist in the specified clinic."""

    def __init__(self) -> None:
        super().__init__("Doctor not found.")


class DuplicateDoctorProfileError(Exception):
    """Raised when a clinic membership already has a doctor profile."""

    def __init__(self) -> None:
        super().__init__("A doctor profile already exists for this clinic membership.")


class InvalidDoctorMembershipError(Exception):
    """Raised when the linked membership is missing, inactive, or not a doctor."""


class InactiveDoctorError(Exception):
    """Raised when a doctor profile or its linked membership/user is inactive."""


def _doctor_exists_for_membership(
    db: Session,
    *,
    clinic_membership_id: int,
) -> bool:
    stmt = select(Doctor.id).where(
        Doctor.clinic_membership_id == clinic_membership_id
    )
    return db.scalar(stmt) is not None


def _load_doctor_relations(
    db: Session,
    doctor: Doctor,
    *,
    current_read: bool = False,
) -> Doctor:
    if current_read:
        membership = db.scalar(
            select(ClinicMembership)
            .where(ClinicMembership.id == doctor.clinic_membership_id)
            .execution_options(populate_existing=True)
            .with_for_update(read=True)
        )
        if membership is not None:
            db.scalar(
                select(User)
                .where(User.id == membership.user_id)
                .execution_options(populate_existing=True)
                .with_for_update(read=True)
            )
            _ = membership.user
    _ = doctor.membership
    if doctor.membership is not None:
        _ = doctor.membership.user
    return doctor


def get_doctor(db: Session, *, clinic_id: int, doctor_id: int) -> Doctor:
    """Retrieve a doctor profile strictly scoped to clinic_id."""
    stmt = (
        select(Doctor)
        .options(joinedload(Doctor.membership).joinedload(ClinicMembership.user))
        .where(
            Doctor.id == doctor_id,
            Doctor.clinic_id == clinic_id,
        )
    )
    doctor = db.scalar(stmt)
    if doctor is None:
        raise DoctorNotFoundError()
    return doctor


def _check_doctor_usability(doctor: Doctor) -> None:
    if not doctor.is_active:
        raise InactiveDoctorError("Doctor profile is inactive.")
    if doctor.membership is None or not doctor.membership.is_active:
        raise InactiveDoctorError("Doctor's clinic membership is inactive.")
    if doctor.membership.role != ClinicRole.DOCTOR:
        raise InvalidDoctorMembershipError(
            "Linked clinic membership does not have the doctor role."
        )
    if doctor.membership.user is None or not doctor.membership.user.is_active:
        raise InactiveDoctorError("Doctor's user account is inactive.")


def get_locked_doctor(
    db: Session,
    *,
    clinic_id: int,
    doctor_id: int,
) -> Doctor:
    """Lock only the clinic doctor row (FOR UPDATE) without locking parent membership/user."""
    stmt = (
        select(Doctor)
        .where(
            Doctor.id == doctor_id,
            Doctor.clinic_id == clinic_id,
        )
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    doctor = db.scalar(stmt)
    if doctor is None:
        raise DoctorNotFoundError()
    return doctor


def validate_locked_doctor(
    db: Session,
    doctor: Doctor,
    *,
    require_usable: bool = True,
) -> Doctor:
    """Refresh locked doctor's membership/user after Clinic lock and optionally validate usability."""
    _load_doctor_relations(db, doctor, current_read=True)
    if require_usable:
        _check_doctor_usability(doctor)
    return doctor


def get_usable_doctor(
    db: Session,
    *,
    clinic_id: int,
    doctor_id: int,
    for_update: bool = False,
) -> Doctor:
    """Fetch a doctor and ensure profile, membership (role=doctor), and user are active.

    When for_update=True, preserves the strict DAG: Doctor (FOR UPDATE) ->
    Clinic (LOCK IN SHARE MODE) -> ClinicMembership/User (LOCK IN SHARE MODE).
    """
    if for_update:
        doctor = get_locked_doctor(db, clinic_id=clinic_id, doctor_id=doctor_id)
        lock_active_clinic_shared(db, clinic_id=clinic_id)
        return validate_locked_doctor(db, doctor, require_usable=True)

    doctor = get_doctor(db, clinic_id=clinic_id, doctor_id=doctor_id)
    if doctor.clinic is None or not doctor.clinic.is_active:
        raise InactiveClinicError()
    _check_doctor_usability(doctor)
    return doctor


def list_doctors(db: Session, *, clinic_id: int) -> list[Doctor]:
    """List usable active doctors for a clinic."""
    stmt = (
        select(Doctor)
        .join(ClinicMembership, Doctor.clinic_membership_id == ClinicMembership.id)
        .join(User, ClinicMembership.user_id == User.id)
        .options(joinedload(Doctor.membership).joinedload(ClinicMembership.user))
        .where(
            Doctor.clinic_id == clinic_id,
            Doctor.is_active.is_(True),
            ClinicMembership.is_active.is_(True),
            ClinicMembership.role == ClinicRole.DOCTOR,
            User.is_active.is_(True),
        )
        .order_by(Doctor.id.asc())
    )
    return list(db.scalars(stmt).all())


def create_doctor(
    db: Session,
    *,
    clinic_id: int,
    payload: DoctorCreateRequest,
) -> Doctor:
    """Create a clinic doctor profile linked to an active doctor membership."""
    membership_id = payload.clinic_membership_id
    try:
        lock_active_clinic_shared(db, clinic_id=clinic_id)
        membership = db.scalar(
            select(ClinicMembership)
            .where(
                ClinicMembership.id == membership_id,
                ClinicMembership.clinic_id == clinic_id,
            )
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if membership is None:
            raise InvalidDoctorMembershipError("Clinic membership not found.")
        if not membership.is_active:
            raise InvalidDoctorMembershipError(
                "Cannot create a doctor profile for an inactive clinic membership."
            )
        if membership.role != ClinicRole.DOCTOR:
            raise InvalidDoctorMembershipError(
                "Doctor profile requires a membership with the doctor role."
            )

        user = db.scalar(
            select(User)
            .where(User.id == membership.user_id)
            .execution_options(populate_existing=True)
            .with_for_update(read=True)
        )
        if user is None or not user.is_active:
            raise InvalidDoctorMembershipError(
                "Cannot create a doctor profile for an inactive user."
            )

        if _doctor_exists_for_membership(
            db,
            clinic_membership_id=membership_id,
        ):
            raise DuplicateDoctorProfileError()

        doctor = Doctor(
            clinic_id=clinic_id,
            clinic_membership_id=membership_id,
            specialty=payload.specialty,
            consultation_duration_minutes=payload.consultation_duration_minutes,
        )
        db.add(doctor)
        db.commit()
    except IntegrityError:
        db.rollback()
        if _doctor_exists_for_membership(
            db,
            clinic_membership_id=membership_id,
        ):
            raise DuplicateDoctorProfileError()
        raise
    except Exception:
        db.rollback()
        raise

    db.refresh(doctor)
    return _load_doctor_relations(db, doctor)


def update_doctor(
    db: Session,
    *,
    clinic_id: int,
    doctor_id: int,
    payload: DoctorUpdateRequest,
) -> Doctor:
    """Update specialty or consultation duration for an active usable doctor."""
    try:
        doctor = get_usable_doctor(
            db,
            clinic_id=clinic_id,
            doctor_id=doctor_id,
            for_update=True,
        )

        updates = payload.model_dump(exclude_unset=True)
        for field, value in updates.items():
            setattr(doctor, field, value)

        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(doctor)
    return _load_doctor_relations(db, doctor)


def deactivate_doctor(
    db: Session,
    *,
    clinic_id: int,
    doctor_id: int,
) -> Doctor:
    """Soft-deactivate a clinic doctor profile."""
    try:
        doctor = get_locked_doctor(db, clinic_id=clinic_id, doctor_id=doctor_id)
        lock_active_clinic_shared(db, clinic_id=clinic_id)
        if not doctor.is_active:
            raise InactiveDoctorError("Doctor profile is already inactive.")

        doctor.is_active = False
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(doctor)
    return _load_doctor_relations(db, doctor)
