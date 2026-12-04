from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import TypeVar
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, joinedload

from app.models.appointment import (
    BLOCKING_APPOINTMENT_STATUSES,
    Appointment,
    AppointmentStatus,
)
from app.models.clinic import Clinic
from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.models.doctor import Doctor
from app.models.doctor_schedule import DoctorAvailability, DoctorTimeOff
from app.models.patient import Patient
from app.schemas.appointment import (
    AppointmentCreateRequest,
    AppointmentStatusUpdateRequest,
    AppointmentUpdateRequest,
)
from app.services.clinic_membership_service import (
    is_mysql_deadlock_error,
    lock_active_clinic_shared,
)
from app.services.doctor_service import (
    get_locked_doctor,
    get_usable_doctor,
    validate_locked_doctor,
)
from app.services.patient_service import InactivePatientError, get_patient

_MAX_LOCK_RETRY_ATTEMPTS = 3
_T = TypeVar("_T")

_ALLOWED_STATUS_TRANSITIONS: dict[AppointmentStatus, frozenset[AppointmentStatus]] = {
    AppointmentStatus.SCHEDULED: frozenset(
        {
            AppointmentStatus.CONFIRMED,
            AppointmentStatus.CHECKED_IN,
            AppointmentStatus.COMPLETED,
            AppointmentStatus.CANCELLED,
            AppointmentStatus.NO_SHOW,
        }
    ),
    AppointmentStatus.CONFIRMED: frozenset(
        {
            AppointmentStatus.CHECKED_IN,
            AppointmentStatus.COMPLETED,
            AppointmentStatus.CANCELLED,
            AppointmentStatus.NO_SHOW,
        }
    ),
    AppointmentStatus.CHECKED_IN: frozenset(
        {
            AppointmentStatus.COMPLETED,
            AppointmentStatus.CANCELLED,
            AppointmentStatus.NO_SHOW,
        }
    ),
    AppointmentStatus.COMPLETED: frozenset(),
    AppointmentStatus.CANCELLED: frozenset(),
    AppointmentStatus.NO_SHOW: frozenset(),
}

_TERMINAL_STATUSES: frozenset[AppointmentStatus] = frozenset(
    {
        AppointmentStatus.COMPLETED,
        AppointmentStatus.CANCELLED,
        AppointmentStatus.NO_SHOW,
    }
)


class AppointmentNotFoundError(Exception):
    """Raised when an appointment does not exist in the specified clinic."""

    def __init__(self) -> None:
        super().__init__("Appointment not found.")


class AppointmentConflictError(Exception):
    """Raised when an appointment violates schedule, time-off, or overlap rules."""


class AppointmentStateError(Exception):
    """Raised when an appointment state transition or edit is invalid."""


class AppointmentPermissionError(Exception):
    """Raised when the acting clinic member cannot modify this appointment."""


class _StaleAppointmentDoctorError(Exception):
    """Internal signal when an appointment's doctor_id changed before locking."""


def _execute_locked_write(db: Session, operation: Callable[[], _T]) -> _T:
    """Run a locked write operation with rollback cleanup and bounded retries."""
    for attempt in range(1, _MAX_LOCK_RETRY_ATTEMPTS + 1):
        try:
            return operation()
        except _StaleAppointmentDoctorError:
            db.rollback()
            if attempt == _MAX_LOCK_RETRY_ATTEMPTS:
                raise AppointmentConflictError(
                    "Appointment changed concurrently while acquiring locks; please retry."
                )
        except OperationalError as exc:
            db.rollback()
            if is_mysql_deadlock_error(exc) and attempt < _MAX_LOCK_RETRY_ATTEMPTS:
                continue
            raise
        except Exception:
            db.rollback()
            raise
    raise RuntimeError("Unreachable lock retry loop termination.")


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _resolve_clinic_zoneinfo(timezone_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise AppointmentStateError("Clinic timezone configuration is invalid.") from exc


@dataclass(frozen=True)
class LocalWallClockSegment:
    """One contiguous local wall-clock segment under a constant UTC offset."""

    day_of_week: int
    local_date: date
    start_time: time
    end_time: time


def _find_first_offset_transition(
    starts_utc: datetime,
    last_moment_utc: datetime,
    clinic_tz: ZoneInfo,
    initial_offset: timedelta,
) -> datetime:
    """Binary search for the exact UTC instant where UTC offset first changes."""
    lo = starts_utc
    hi = last_moment_utc
    step = timedelta(microseconds=1)
    while hi - lo > step:
        mid = lo + (hi - lo) // 2
        if mid.astimezone(clinic_tz).utcoffset() == initial_offset:
            lo = mid
        else:
            hi = mid
    return hi


def split_utc_interval_into_local_segments(
    starts_utc: datetime,
    ends_utc: datetime,
    clinic_tz: ZoneInfo,
) -> list[LocalWallClockSegment]:
    """Split a UTC instant interval into local wall-clock segments across offset transitions.

    Uses generic UTC-instant transition detection (no hardcoded transition times).
    Rejects intervals spanning across a clinic-local calendar date (including ending
    at exact midnight) or wrapping across a midnight UTC-offset transition.
    """
    if starts_utc >= ends_utc:
        raise AppointmentStateError("starts_at must be strictly before ends_at.")

    starts_local = starts_utc.astimezone(clinic_tz)
    ends_local = ends_utc.astimezone(clinic_tz)
    if starts_local.date() != ends_local.date():
        raise AppointmentConflictError(
            "Appointments cannot span across calendar dates in the clinic's timezone "
            "(including ending at midnight)."
        )

    target_date = starts_local.date()
    segments: list[LocalWallClockSegment] = []
    cur_utc = starts_utc
    one_us = timedelta(microseconds=1)

    while cur_utc < ends_utc:
        cur_local = cur_utc.astimezone(clinic_tz)
        if cur_local.date() != target_date:
            raise AppointmentConflictError(
                "Appointments cannot span across calendar dates in the clinic's timezone."
            )
        cur_offset = cur_local.utcoffset()
        if cur_offset is None:
            raise AppointmentStateError("Clinic timezone did not resolve a UTC offset.")

        seg_last_utc = ends_utc - one_us
        seg_last_local = seg_last_utc.astimezone(clinic_tz)
        if seg_last_local.date() != target_date:
            raise AppointmentConflictError(
                "Appointments cannot span across calendar dates in the clinic's timezone."
            )

        if seg_last_local.utcoffset() == cur_offset:
            next_utc = ends_utc
        else:
            next_utc = _find_first_offset_transition(
                cur_utc, seg_last_utc, clinic_tz, cur_offset
            )

        # Evaluate segment end under cur_offset so a fall-back transition at next_utc
        # retains the pre-transition wall-clock end rather than jumping backward.
        seg_end_naive = (next_utc + cur_offset).replace(tzinfo=None)
        if seg_end_naive.date() != target_date:
            raise AppointmentConflictError(
                "Appointment interval spans through local midnight or a midnight offset "
                "transition and cannot be represented by daily clinic availability."
            )

        seg_start_time = cur_local.timetz().replace(tzinfo=None)
        seg_end_time = seg_end_naive.time()
        if seg_start_time >= seg_end_time:
            raise AppointmentConflictError(
                "Appointment interval cannot be represented within a single local day."
            )

        segments.append(
            LocalWallClockSegment(
                day_of_week=cur_local.weekday(),
                local_date=target_date,
                start_time=seg_start_time,
                end_time=seg_end_time,
            )
        )
        cur_utc = next_utc

    return segments


def _first_utc_instant_of_local_date(
    target_date: date,
    clinic_tz: ZoneInfo,
) -> datetime:
    """Resolve the first UTC instant whose clinic-local calendar date is >= target_date."""
    utc_fold0 = datetime(
        target_date.year,
        target_date.month,
        target_date.day,
        0,
        0,
        tzinfo=clinic_tz,
        fold=0,
    ).astimezone(timezone.utc)
    if utc_fold0.astimezone(clinic_tz).date() == target_date:
        return utc_fold0

    # Handle zones where midnight itself is skipped by a spring-forward transition.
    utc_midday = datetime.combine(
        target_date, time(12, 0), tzinfo=clinic_tz
    ).astimezone(timezone.utc)
    if utc_fold0.astimezone(clinic_tz).date() < target_date:
        lo = utc_fold0
        hi = utc_midday
        step = timedelta(microseconds=1)
        while hi - lo > step:
            mid = lo + (hi - lo) // 2
            if mid.astimezone(clinic_tz).date() < target_date:
                lo = mid
            else:
                hi = mid
        return hi

    return utc_fold0


def _local_date_bounds_utc(
    appointment_date: date,
    clinic_tz: ZoneInfo,
) -> tuple[datetime, datetime]:
    """Compute exact UTC [start, end) boundaries for a clinic-local calendar date."""
    return (
        _first_utc_instant_of_local_date(appointment_date, clinic_tz),
        _first_utc_instant_of_local_date(appointment_date + timedelta(days=1), clinic_tz),
    )


def _validate_doctor_schedule_and_conflicts(
    db: Session,
    *,
    clinic_id: int,
    clinic_timezone: str,
    doctor: Doctor,
    starts_at: datetime,
    ends_at: datetime,
    exclude_appointment_id: int | None = None,
) -> None:
    starts_utc = _as_utc(starts_at)
    ends_utc = _as_utc(ends_at)

    if starts_utc >= ends_utc:
        raise AppointmentStateError("starts_at must be strictly before ends_at.")
    if starts_utc <= datetime.now(timezone.utc):
        raise AppointmentStateError("Appointment start time must be in the future.")

    clinic_tz = _resolve_clinic_zoneinfo(clinic_timezone)
    segments = split_utc_interval_into_local_segments(starts_utc, ends_utc, clinic_tz)

    for segment in segments:
        matching_availability = db.scalar(
            select(DoctorAvailability.id)
            .where(
                DoctorAvailability.clinic_id == clinic_id,
                DoctorAvailability.doctor_id == doctor.id,
                DoctorAvailability.day_of_week == segment.day_of_week,
                DoctorAvailability.is_active.is_(True),
                DoctorAvailability.start_time <= segment.start_time,
                DoctorAvailability.end_time >= segment.end_time,
            )
            .with_for_update()
        )
        if matching_availability is None:
            raise AppointmentConflictError(
                "Requested time is outside the doctor's working availability."
            )

    checked_dates = {segment.local_date for segment in segments}
    for local_day in sorted(checked_dates):
        overlapping_time_off = db.scalar(
            select(DoctorTimeOff.id)
            .where(
                DoctorTimeOff.clinic_id == clinic_id,
                DoctorTimeOff.doctor_id == doctor.id,
                DoctorTimeOff.is_active.is_(True),
                DoctorTimeOff.start_date <= local_day,
                DoctorTimeOff.end_date >= local_day,
            )
            .with_for_update()
        )
        if overlapping_time_off is not None:
            raise AppointmentConflictError(
                "Requested time overlaps with doctor time-off."
            )

    overlap_stmt = (
        select(Appointment.id)
        .where(
            Appointment.clinic_id == clinic_id,
            Appointment.doctor_id == doctor.id,
            Appointment.status.in_(BLOCKING_APPOINTMENT_STATUSES),
            Appointment.starts_at < ends_utc,
            Appointment.ends_at > starts_utc,
        )
        .with_for_update()
    )
    if exclude_appointment_id is not None:
        overlap_stmt = overlap_stmt.where(Appointment.id != exclude_appointment_id)

    overlapping_appointment = db.scalar(overlap_stmt)
    if overlapping_appointment is not None:
        raise AppointmentConflictError(
            "Requested time overlaps an existing appointment for this doctor."
        )


def _get_active_clinic_patient(
    db: Session,
    *,
    clinic_id: int,
    patient_id: int,
    for_update: bool = False,
) -> Patient:
    patient = get_patient(
        db,
        clinic_id=clinic_id,
        patient_id=patient_id,
        for_update=for_update,
    )
    if not patient.is_active:
        raise InactivePatientError(
            "Cannot schedule an appointment for an inactive patient."
        )
    return patient


def _lock_appointment_with_doctors(
    db: Session,
    *,
    clinic_id: int,
    appointment_id: int,
    target_doctor_id: int | None = None,
    require_usable_target: bool = False,
) -> tuple[Appointment, Doctor, Doctor | None, Clinic]:
    """Acquire Doctor(s) -> Clinic(S) -> ClinicMembership/User(S) -> Appointment lock order."""
    discovered_doctor_id = db.scalar(
        select(Appointment.doctor_id).where(
            Appointment.id == appointment_id,
            Appointment.clinic_id == clinic_id,
        )
    )
    if discovered_doctor_id is None:
        raise AppointmentNotFoundError()

    doctor_ids_to_lock = (
        sorted({discovered_doctor_id, target_doctor_id})
        if target_doctor_id is not None
        else [discovered_doctor_id]
    )
    locked_doctors_by_id: dict[int, Doctor] = {}
    for doc_id in doctor_ids_to_lock:
        locked_doctors_by_id[doc_id] = get_locked_doctor(
            db,
            clinic_id=clinic_id,
            doctor_id=doc_id,
        )

    clinic = lock_active_clinic_shared(db, clinic_id=clinic_id)

    for doc_id in doctor_ids_to_lock:
        should_require_usable = require_usable_target and (
            doc_id == target_doctor_id
            or (target_doctor_id is None and doc_id == discovered_doctor_id)
        )
        validate_locked_doctor(
            db,
            locked_doctors_by_id[doc_id],
            require_usable=should_require_usable,
        )

    appointment = db.scalar(
        select(Appointment)
        .where(
            Appointment.id == appointment_id,
            Appointment.clinic_id == clinic_id,
        )
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    if appointment is None:
        raise AppointmentNotFoundError()
    if appointment.doctor_id != discovered_doctor_id:
        raise _StaleAppointmentDoctorError()

    locked_current_doctor = locked_doctors_by_id[discovered_doctor_id]
    locked_target_doctor = (
        locked_doctors_by_id[target_doctor_id]
        if target_doctor_id is not None
        else None
    )
    return appointment, locked_current_doctor, locked_target_doctor, clinic


def create_appointment(
    db: Session,
    *,
    actor_membership: ClinicMembership,
    payload: AppointmentCreateRequest,
) -> Appointment:
    """Book a new appointment while locking Doctor -> Clinic(S) -> Membership/User(S) -> Patient -> Overlaps."""
    clinic_id = actor_membership.clinic_id
    actor_user_id = actor_membership.user_id

    def _run() -> Appointment:
        doctor = get_usable_doctor(
            db,
            clinic_id=clinic_id,
            doctor_id=payload.doctor_id,
            for_update=True,
        )
        patient = _get_active_clinic_patient(
            db,
            clinic_id=clinic_id,
            patient_id=payload.patient_id,
            for_update=True,
        )
        _validate_doctor_schedule_and_conflicts(
            db,
            clinic_id=clinic_id,
            clinic_timezone=doctor.clinic.timezone,
            doctor=doctor,
            starts_at=payload.starts_at,
            ends_at=payload.ends_at,
        )

        appointment = Appointment(
            clinic_id=clinic_id,
            patient_id=patient.id,
            doctor_id=doctor.id,
            starts_at=payload.starts_at,
            ends_at=payload.ends_at,
            status=AppointmentStatus.SCHEDULED.value,
            reason=payload.reason,
            created_by_user_id=actor_user_id,
        )
        db.add(appointment)
        db.commit()
        db.refresh(appointment)
        return appointment

    return _execute_locked_write(db, _run)


def get_appointment(
    db: Session,
    *,
    clinic_id: int,
    appointment_id: int,
) -> Appointment:
    """Retrieve a single appointment strictly scoped to clinic_id."""
    stmt = (
        select(Appointment)
        .options(joinedload(Appointment.doctor))
        .where(
            Appointment.id == appointment_id,
            Appointment.clinic_id == clinic_id,
        )
    )
    appointment = db.scalar(stmt)
    if appointment is None:
        raise AppointmentNotFoundError()
    return appointment


def list_appointments(
    db: Session,
    *,
    clinic_id: int,
    appointment_date: date | None = None,
    doctor_id: int | None = None,
    patient_id: int | None = None,
    status: AppointmentStatus | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Appointment], int]:
    """List and filter clinic appointments with pagination."""
    filters = [Appointment.clinic_id == clinic_id]
    if appointment_date is not None:
        clinic_timezone = db.scalar(
            select(Clinic.timezone).where(Clinic.id == clinic_id)
        )
        if clinic_timezone is None:
            return [], 0
        day_start, day_end = _local_date_bounds_utc(
            appointment_date, _resolve_clinic_zoneinfo(clinic_timezone)
        )
        filters.append(Appointment.starts_at >= day_start)
        filters.append(Appointment.starts_at < day_end)
    if doctor_id is not None:
        filters.append(Appointment.doctor_id == doctor_id)
    if patient_id is not None:
        filters.append(Appointment.patient_id == patient_id)
    if status is not None:
        filters.append(Appointment.status == status.value)

    total = db.scalar(select(func.count(Appointment.id)).where(*filters)) or 0
    items = list(
        db.scalars(
            select(Appointment)
            .where(*filters)
            .order_by(Appointment.starts_at.asc(), Appointment.id.asc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return items, total


def update_appointment(
    db: Session,
    *,
    actor_membership: ClinicMembership,
    appointment_id: int,
    payload: AppointmentUpdateRequest,
) -> Appointment:
    """Reschedule or update reason on an active non-terminal appointment."""
    clinic_id = actor_membership.clinic_id
    updates = payload.model_dump(exclude_unset=True)
    requested_doctor_id = updates.get("doctor_id")
    schedule_changed = (
        "doctor_id" in updates
        or "starts_at" in updates
        or "ends_at" in updates
    )

    def _run() -> Appointment:
        appointment, locked_current_doctor, locked_target_doctor, clinic = (
            _lock_appointment_with_doctors(
                db,
                clinic_id=clinic_id,
                appointment_id=appointment_id,
                target_doctor_id=requested_doctor_id,
                require_usable_target=schedule_changed,
            )
        )

        current_status = AppointmentStatus(appointment.status)
        if current_status in _TERMINAL_STATUSES:
            raise AppointmentStateError(
                f"Cannot modify or reschedule an appointment with status '{current_status.value}'."
            )

        if schedule_changed:
            target_doctor = (
                locked_target_doctor
                if locked_target_doctor is not None
                else locked_current_doctor
            )
            new_starts_at = updates.get("starts_at", _as_utc(appointment.starts_at))
            new_ends_at = updates.get("ends_at", _as_utc(appointment.ends_at))
            _validate_doctor_schedule_and_conflicts(
                db,
                clinic_id=clinic_id,
                clinic_timezone=clinic.timezone,
                doctor=target_doctor,
                starts_at=new_starts_at,
                ends_at=new_ends_at,
                exclude_appointment_id=appointment.id,
            )
            appointment.doctor_id = target_doctor.id
            appointment.starts_at = new_starts_at
            appointment.ends_at = new_ends_at

        if "reason" in updates:
            appointment.reason = updates["reason"]

        db.commit()
        db.refresh(appointment)
        return appointment

    return _execute_locked_write(db, _run)


def _ensure_actor_can_transition_appointment(
    *,
    actor_role: ClinicRole | str,
    actor_membership_id: int,
    doctor: Doctor | None,
) -> None:
    if actor_role in (
        ClinicRole.OWNER,
        ClinicRole.ADMIN,
        ClinicRole.RECEPTIONIST,
    ):
        return
    if (
        actor_role == ClinicRole.DOCTOR
        and doctor is not None
        and doctor.clinic_membership_id == actor_membership_id
    ):
        return
    raise AppointmentPermissionError(
        "You do not have permission to update this appointment's status."
    )


def update_appointment_status(
    db: Session,
    *,
    actor_membership: ClinicMembership,
    appointment_id: int,
    payload: AppointmentStatusUpdateRequest,
) -> Appointment:
    """Transition an appointment's status using Doctor -> Appointment lock order."""
    clinic_id = actor_membership.clinic_id
    actor_role = ClinicRole(actor_membership.role)
    actor_membership_id = actor_membership.id

    def _run() -> Appointment:
        appointment, locked_doctor, _, _ = _lock_appointment_with_doctors(
            db,
            clinic_id=clinic_id,
            appointment_id=appointment_id,
            require_usable_target=False,
        )
        _ensure_actor_can_transition_appointment(
            actor_role=actor_role,
            actor_membership_id=actor_membership_id,
            doctor=locked_doctor,
        )

        current_status = AppointmentStatus(appointment.status)
        allowed_targets = _ALLOWED_STATUS_TRANSITIONS[current_status]
        if payload.status not in allowed_targets:
            raise AppointmentStateError(
                f"Cannot transition appointment from '{current_status.value}' to '{payload.status.value}'."
            )

        appointment.status = payload.status.value
        db.commit()
        db.refresh(appointment)
        return appointment

    return _execute_locked_write(db, _run)


def cancel_appointment(
    db: Session,
    *,
    actor_membership: ClinicMembership,
    appointment_id: int,
) -> Appointment:
    """Cancel an active appointment and release its scheduled time slot."""
    return update_appointment_status(
        db,
        actor_membership=actor_membership,
        appointment_id=appointment_id,
        payload=AppointmentStatusUpdateRequest(status=AppointmentStatus.CANCELLED),
    )
