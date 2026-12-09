from collections.abc import Callable
from typing import TypeVar

from sqlalchemy import delete, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.models.doctor import Doctor
from app.models.doctor_schedule import DoctorAvailability, DoctorTimeOff
from app.schemas.doctor_schedule import (
    DoctorAvailabilityPutRequest,
    DoctorTimeOffCreateRequest,
)
from app.services.clinic_membership_service import is_mysql_deadlock_error
from app.services.doctor_service import get_doctor, get_usable_doctor

_MAX_SCHEDULE_LOCK_RETRIES = 3
_T = TypeVar("_T")


class SchedulePermissionError(Exception):
    """Raised when the actor is not authorized to mutate a doctor's schedule."""

    def __init__(self) -> None:
        super().__init__(
            "Only clinic owners, admins, or the doctor themselves can manage this schedule."
        )


class TimeOffNotFoundError(Exception):
    """Raised when a time-off entry does not exist for the doctor in this clinic."""

    def __init__(self) -> None:
        super().__init__("Time-off entry not found.")


class TimeOffConflictError(Exception):
    """Raised when a time-off entry overlaps an existing active leave or is inactive."""


def _ensure_can_manage_doctor_schedule(
    actor_role: ClinicRole | str,
    actor_membership_id: int,
    doctor: Doctor,
) -> None:
    if actor_role in (ClinicRole.OWNER, ClinicRole.ADMIN):
        return
    if (
        actor_role == ClinicRole.DOCTOR
        and actor_membership_id == doctor.clinic_membership_id
    ):
        return
    raise SchedulePermissionError()


def _execute_schedule_write(db: Session, operation: Callable[[], _T]) -> _T:
    for attempt in range(1, _MAX_SCHEDULE_LOCK_RETRIES + 1):
        try:
            return operation()
        except OperationalError as exc:
            db.rollback()
            if is_mysql_deadlock_error(exc) and attempt < _MAX_SCHEDULE_LOCK_RETRIES:
                continue
            raise
        except Exception:
            db.rollback()
            raise
    raise RuntimeError("Unreachable schedule lock retry exit.")


def list_doctor_availability(
    db: Session,
    *,
    clinic_id: int,
    doctor_id: int,
) -> list[DoctorAvailability]:
    """Return weekly availability entries for a clinic doctor."""
    doctor = get_doctor(db, clinic_id=clinic_id, doctor_id=doctor_id)
    stmt = (
        select(DoctorAvailability)
        .where(
            DoctorAvailability.clinic_id == clinic_id,
            DoctorAvailability.doctor_id == doctor.id,
        )
        .order_by(
            DoctorAvailability.day_of_week.asc(),
            DoctorAvailability.start_time.asc(),
            DoctorAvailability.id.asc(),
        )
    )
    return list(db.scalars(stmt).all())


def replace_doctor_availability(
    db: Session,
    *,
    actor_membership: ClinicMembership,
    doctor_id: int,
    payload: DoctorAvailabilityPutRequest,
) -> list[DoctorAvailability]:
    """Atomically replace a usable doctor's weekly recurring availability."""
    clinic_id = actor_membership.clinic_id
    actor_role = ClinicRole(actor_membership.role)
    actor_membership_id = actor_membership.id

    def _run() -> list[DoctorAvailability]:
        doctor = get_usable_doctor(
            db,
            clinic_id=clinic_id,
            doctor_id=doctor_id,
            for_update=True,
        )
        _ensure_can_manage_doctor_schedule(actor_role, actor_membership_id, doctor)

        db.execute(
            delete(DoctorAvailability).where(
                DoctorAvailability.clinic_id == clinic_id,
                DoctorAvailability.doctor_id == doctor.id,
            )
        )

        entries = [
            DoctorAvailability(
                clinic_id=clinic_id,
                doctor_id=doctor.id,
                day_of_week=period.day_of_week,
                start_time=period.start_time,
                end_time=period.end_time,
                is_active=period.is_active,
            )
            for period in payload.periods
        ]
        db.add_all(entries)
        db.flush()
        created_ids = [entry.id for entry in entries]
        db.commit()
        if not created_ids:
            return []
        refreshed = list(
            db.scalars(
                select(DoctorAvailability)
                .where(DoctorAvailability.id.in_(created_ids))
                .order_by(
                    DoctorAvailability.day_of_week.asc(),
                    DoctorAvailability.start_time.asc(),
                    DoctorAvailability.id.asc(),
                )
            ).all()
        )
        return refreshed

    return _execute_schedule_write(db, _run)


def list_doctor_time_off(
    db: Session,
    *,
    clinic_id: int,
    doctor_id: int,
) -> list[DoctorTimeOff]:
    """Return active time-off entries for a clinic doctor."""
    doctor = get_doctor(db, clinic_id=clinic_id, doctor_id=doctor_id)
    stmt = (
        select(DoctorTimeOff)
        .where(
            DoctorTimeOff.clinic_id == clinic_id,
            DoctorTimeOff.doctor_id == doctor.id,
            DoctorTimeOff.is_active.is_(True),
        )
        .order_by(
            DoctorTimeOff.start_date.asc(),
            DoctorTimeOff.end_date.asc(),
            DoctorTimeOff.id.asc(),
        )
    )
    return list(db.scalars(stmt).all())


def create_doctor_time_off(
    db: Session,
    *,
    actor_membership: ClinicMembership,
    doctor_id: int,
    payload: DoctorTimeOffCreateRequest,
) -> DoctorTimeOff:
    """Create a non-overlapping active time-off range for a usable doctor."""
    clinic_id = actor_membership.clinic_id
    actor_role = ClinicRole(actor_membership.role)
    actor_membership_id = actor_membership.id

    def _run() -> DoctorTimeOff:
        doctor = get_usable_doctor(
            db,
            clinic_id=clinic_id,
            doctor_id=doctor_id,
            for_update=True,
        )
        _ensure_can_manage_doctor_schedule(actor_role, actor_membership_id, doctor)

        overlapping = db.scalar(
            select(DoctorTimeOff.id)
            .where(
                DoctorTimeOff.clinic_id == clinic_id,
                DoctorTimeOff.doctor_id == doctor.id,
                DoctorTimeOff.is_active.is_(True),
                DoctorTimeOff.start_date <= payload.end_date,
                DoctorTimeOff.end_date >= payload.start_date,
            )
            .with_for_update()
        )
        if overlapping is not None:
            raise TimeOffConflictError(
                "Time-off range overlaps an existing active time-off entry."
            )

        entry = DoctorTimeOff(
            clinic_id=clinic_id,
            doctor_id=doctor.id,
            start_date=payload.start_date,
            end_date=payload.end_date,
            reason=payload.reason,
            is_active=True,
        )
        db.add(entry)
        db.commit()
        db.refresh(entry)
        return entry

    return _execute_schedule_write(db, _run)


def deactivate_doctor_time_off(
    db: Session,
    *,
    actor_membership: ClinicMembership,
    doctor_id: int,
    time_off_id: int,
) -> DoctorTimeOff:
    """Soft-deactivate a doctor time-off entry."""
    clinic_id = actor_membership.clinic_id
    actor_role = ClinicRole(actor_membership.role)
    actor_membership_id = actor_membership.id

    def _run() -> DoctorTimeOff:
        doctor = get_usable_doctor(
            db,
            clinic_id=clinic_id,
            doctor_id=doctor_id,
            for_update=True,
        )
        _ensure_can_manage_doctor_schedule(actor_role, actor_membership_id, doctor)

        entry = db.scalar(
            select(DoctorTimeOff)
            .where(
                DoctorTimeOff.id == time_off_id,
                DoctorTimeOff.doctor_id == doctor.id,
                DoctorTimeOff.clinic_id == clinic_id,
            )
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if entry is None:
            raise TimeOffNotFoundError()
        if not entry.is_active:
            raise TimeOffConflictError("Time-off entry is already inactive.")

        entry.is_active = False
        db.commit()
        db.refresh(entry)
        return entry

    return _execute_schedule_write(db, _run)
