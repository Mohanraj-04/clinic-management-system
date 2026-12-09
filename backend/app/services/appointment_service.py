from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from typing import Any, Literal, TypeVar
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, joinedload

from app.core.phone import (
    normalize_person_name,
    normalize_phone,
    phones_match,
)
from app.models.api_key import ApiKey
from app.models.appointment import (
    BLOCKING_APPOINTMENT_STATUSES,
    Appointment,
    AppointmentSource,
    AppointmentStatus,
    PaymentMode,
    PaymentStatus,
)
from app.models.appointment_token_counter import AppointmentTokenCounter
from app.models.clinic import Clinic
from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.models.doctor import Doctor
from app.models.doctor_schedule import DoctorAvailability, DoctorTimeOff
from app.models.idempotency_key import IdempotencyKey
from app.models.patient import Patient
from app.schemas.appointment import (
    AppointmentCreateRequest,
    AppointmentResponse,
    AppointmentStatusUpdateRequest,
    AppointmentUpdateRequest,
    CollectPaymentRequest,
    WalkInAppointmentCreateRequest,
)
from app.schemas.integration import IntegrationAppointmentCreateRequest
from app.services.clinic_membership_service import (
    is_mysql_deadlock_error,
    lock_active_clinic_shared,
)
from app.services.doctor_service import (
    get_locked_doctor,
    get_usable_doctor,
    validate_locked_doctor,
)
from app.services.patient_service import (
    InactivePatientError,
    SharedPhoneConflictError,
    acquire_patient_phone_locks,
    build_candidate_summaries,
    get_patient,
    list_active_patients_by_phone,
)
from app.services.webhook_service import build_appointment_webhook_payload

_MAX_LOCK_RETRY_ATTEMPTS = 3
_IDEMPOTENCY_TTL_HOURS = 24
_T = TypeVar("_T")

_ALLOWED_STATUS_TRANSITIONS: dict[AppointmentStatus, frozenset[AppointmentStatus]] = {
    AppointmentStatus.BOOKED: frozenset(
        {
            AppointmentStatus.CHECKED_IN,
            AppointmentStatus.CANCELLED,
            AppointmentStatus.NO_SHOW,
        }
    ),
    AppointmentStatus.CHECKED_IN: frozenset(
        {
            AppointmentStatus.IN_CONSULTATION,
            AppointmentStatus.CANCELLED,
        }
    ),
    AppointmentStatus.IN_CONSULTATION: frozenset(
        {
            AppointmentStatus.COMPLETED,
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


class IdempotencyConflictError(Exception):
    """Raised when an Idempotency-Key is reused with a different request payload."""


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
    patient_id: int | None = None,
    exclude_appointment_id: int | None = None,
    allow_past_grace_minutes: int = 0,
) -> None:
    starts_utc = _as_utc(starts_at)
    ends_utc = _as_utc(ends_at)

    if starts_utc >= ends_utc:
        raise AppointmentStateError("starts_at must be strictly before ends_at.")
    now_utc = datetime.now(timezone.utc)
    if allow_past_grace_minutes > 0:
        if starts_utc < now_utc - timedelta(minutes=allow_past_grace_minutes):
            raise AppointmentStateError(
                f"Walk-in starts_at cannot be more than {allow_past_grace_minutes} minutes in the past."
            )
    elif starts_utc <= now_utc:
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

    participant_filter = (
        or_(Appointment.doctor_id == doctor.id, Appointment.patient_id == patient_id)
        if patient_id is not None
        else (Appointment.doctor_id == doctor.id)
    )
    overlap_stmt = (
        select(Appointment.doctor_id, Appointment.patient_id)
        .where(
            Appointment.clinic_id == clinic_id,
            participant_filter,
            Appointment.status.in_(BLOCKING_APPOINTMENT_STATUSES),
            Appointment.starts_at < ends_utc,
            Appointment.ends_at > starts_utc,
        )
        .with_for_update()
    )
    if exclude_appointment_id is not None:
        overlap_stmt = overlap_stmt.where(Appointment.id != exclude_appointment_id)

    overlapping = db.execute(overlap_stmt).first()
    if overlapping is not None:
        if overlapping[0] == doctor.id:
            raise AppointmentConflictError(
                "Requested time overlaps an existing appointment for this doctor."
            )
        raise AppointmentConflictError(
            "Patient already has an overlapping appointment in this clinic."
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
    lock_patients: bool = False,
) -> tuple[Appointment, Doctor, Doctor | None, Clinic]:
    """Acquire Doctor(s) -> Clinic(S) -> Membership/User(S) -> [Patient(S)] -> Appointment lock order."""
    discovered = db.execute(
        select(Appointment.doctor_id, Appointment.patient_id).where(
            Appointment.id == appointment_id,
            Appointment.clinic_id == clinic_id,
        )
    ).first()
    if discovered is None:
        raise AppointmentNotFoundError()
    discovered_doctor_id, discovered_patient_id = discovered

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

    locked_patient: Patient | None = None
    if lock_patients:
        locked_patient = get_patient(
            db,
            clinic_id=clinic_id,
            patient_id=discovered_patient_id,
            for_update=True,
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
    if appointment.doctor_id != discovered_doctor_id or (
        lock_patients and appointment.patient_id != discovered_patient_id
    ):
        raise _StaleAppointmentDoctorError()

    if lock_patients and locked_patient is not None and not locked_patient.is_active:
        raise InactivePatientError(
            "Cannot schedule an appointment for an inactive patient."
        )

    locked_current_doctor = locked_doctors_by_id[discovered_doctor_id]
    locked_target_doctor = (
        locked_doctors_by_id[target_doctor_id]
        if target_doctor_id is not None
        else None
    )
    return appointment, locked_current_doctor, locked_target_doctor, clinic


def _service_date_for_start(starts_at: datetime, clinic_timezone: str) -> date:
    """Compute clinic-local calendar service date for an appointment start instant."""
    return _as_utc(starts_at).astimezone(_resolve_clinic_zoneinfo(clinic_timezone)).date()


def _allocate_queue_token(
    db: Session,
    *,
    clinic_id: int,
    doctor_id: int,
    service_date: date,
) -> int:
    """Atomically increment and return the daily token number under row locking."""
    stmt = (
        select(AppointmentTokenCounter)
        .where(
            AppointmentTokenCounter.clinic_id == clinic_id,
            AppointmentTokenCounter.doctor_id == doctor_id,
            AppointmentTokenCounter.service_date == service_date,
        )
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    counter = db.scalar(stmt)
    if counter is None:
        try:
            with db.begin_nested():
                counter = AppointmentTokenCounter(
                    clinic_id=clinic_id,
                    doctor_id=doctor_id,
                    service_date=service_date,
                    last_token_number=0,
                )
                db.add(counter)
                db.flush()
        except IntegrityError:
            pass
        counter = db.scalar(stmt)
        if counter is None:
            raise AppointmentConflictError("Unable to initialize appointment queue counter.")

    counter.last_token_number += 1
    db.flush()
    return counter.last_token_number


def _build_webhook_job(
    *,
    clinic: Clinic,
    event: str,
    appointment: Appointment,
    patient: Patient,
    doctor: Doctor,
    previous_status: str | None = None,
    new_status: str | None = None,
) -> dict[str, Any] | None:
    if not (
        clinic.webhook_enabled
        and clinic.webhook_url
        and clinic.webhook_secret_encrypted
    ):
        return None
    doc_user = doctor.membership.user if doctor.membership is not None else None
    doctor_name = doc_user.full_name if doc_user is not None else f"Doctor #{doctor.id}"
    payload = build_appointment_webhook_payload(
        event=event,
        clinic_id=clinic.id,
        clinic_timezone=clinic.timezone,
        appointment_id=appointment.id,
        token_number=appointment.token_number,
        service_date=appointment.service_date.isoformat() if appointment.service_date else None,
        patient_name=patient.full_name,
        patient_phone=patient.phone,
        doctor_name=doctor_name,
        doctor_specialization=doctor.specialty,
        scheduled_at_iso=_as_utc(appointment.starts_at).isoformat(),
        status=appointment.status,
        source=appointment.source,
        fee_amount=f"{Decimal(appointment.fee_amount):.2f}",
        payment_status=appointment.payment_status,
        payment_mode=appointment.payment_mode,
        previous_status=previous_status,
        new_status=new_status,
    )
    return {
        "clinic_id": clinic.id,
        "webhook_url": clinic.webhook_url,
        "secret_encrypted": clinic.webhook_secret_encrypted,
        "payload": payload,
    }


def _ensure_management_for_payment(actor_role: ClinicRole | str) -> None:
    if actor_role not in (
        ClinicRole.OWNER,
        ClinicRole.ADMIN,
        ClinicRole.RECEPTIONIST,
    ):
        raise AppointmentPermissionError(
            "Only owner, admin, or receptionist roles can modify payment details."
        )


def create_appointment(
    db: Session,
    *,
    actor_membership: ClinicMembership | None,
    payload: AppointmentCreateRequest,
    created_by_api_key_id: int | None = None,
    clinic_id_override: int | None = None,
    webhook_out: list[dict[str, Any]] | None = None,
) -> Appointment:
    """Book a new appointment while locking Doctor -> Clinic(S) -> Membership/User(S) -> Patient -> Overlaps -> TokenCounter."""
    if actor_membership is not None:
        clinic_id = actor_membership.clinic_id
        actor_user_id: int | None = actor_membership.user_id
        actor_role: ClinicRole | str = ClinicRole(actor_membership.role)
    elif clinic_id_override is not None and created_by_api_key_id is not None:
        clinic_id = clinic_id_override
        actor_user_id = None
        actor_role = ClinicRole.RECEPTIONIST
    else:
        raise ValueError("Either actor_membership or integration clinic/key ID must be provided.")

    if payload.payment_status == PaymentStatus.PAID or payload.fee_amount > Decimal("0.00"):
        _ensure_management_for_payment(actor_role)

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
        clinic = doctor.clinic
        _validate_doctor_schedule_and_conflicts(
            db,
            clinic_id=clinic_id,
            clinic_timezone=clinic.timezone,
            doctor=doctor,
            starts_at=payload.starts_at,
            ends_at=payload.ends_at,
            patient_id=patient.id,
        )

        service_date = _service_date_for_start(payload.starts_at, clinic.timezone)
        token_number = _allocate_queue_token(
            db,
            clinic_id=clinic_id,
            doctor_id=doctor.id,
            service_date=service_date,
        )
        now_utc = datetime.now(timezone.utc)
        paid = payload.payment_status == PaymentStatus.PAID

        appointment = Appointment(
            clinic_id=clinic_id,
            patient_id=patient.id,
            doctor_id=doctor.id,
            starts_at=payload.starts_at,
            ends_at=payload.ends_at,
            status=AppointmentStatus.BOOKED.value,
            token_number=token_number,
            service_date=service_date,
            source=payload.source.value,
            fee_amount=payload.fee_amount,
            payment_status=payload.payment_status.value,
            payment_mode=payload.payment_mode.value,
            payment_collected_at=now_utc if paid else None,
            payment_collected_by_user_id=actor_user_id if paid else None,
            reason=payload.reason,
            created_by_user_id=actor_user_id,
            created_by_api_key_id=created_by_api_key_id,
        )
        db.add(appointment)
        db.commit()
        db.refresh(appointment)

        if webhook_out is not None:
            job = _build_webhook_job(
                clinic=clinic,
                event="appointment.created",
                appointment=appointment,
                patient=patient,
                doctor=doctor,
            )
            if job is not None:
                webhook_out.append(job)

        return appointment

    return _execute_locked_write(db, _run)


def create_walk_in_appointment(
    db: Session,
    *,
    actor_membership: ClinicMembership,
    payload: WalkInAppointmentCreateRequest,
    webhook_out: list[dict[str, Any]] | None = None,
) -> Appointment:
    """Create a walk-in OPD appointment (finding/creating patient by phone if needed) with atomic queue token."""
    clinic_id = actor_membership.clinic_id
    actor_user_id = actor_membership.user_id
    _ensure_management_for_payment(ClinicRole(actor_membership.role))

    # Walk-in allowance: allow slots starting right now or within a brief 10-min grace window.
    if payload.starts_at < datetime.now(timezone.utc) - timedelta(minutes=10):
        raise AppointmentStateError(
            "Walk-in starts_at cannot be more than 10 minutes in the past."
        )

    def _run() -> Appointment:
        doctor = get_usable_doctor(
            db,
            clinic_id=clinic_id,
            doctor_id=payload.doctor_id,
            for_update=True,
        )
        clinic = doctor.clinic
        now_utc = datetime.now(timezone.utc)

        if payload.patient_id is not None:
            patient = _get_active_clinic_patient(
                db,
                clinic_id=clinic_id,
                patient_id=payload.patient_id,
                for_update=True,
            )
            if payload.patient_full_name and (
                normalize_person_name(payload.patient_full_name)
                != normalize_person_name(patient.full_name)
            ):
                raise SharedPhoneConflictError(
                    code="PATIENT_IDENTITY_MISMATCH",
                    message="Submitted patient_full_name does not match the selected patient_id.",
                    candidates=build_candidate_summaries([patient]),
                )
            if payload.patient_phone:
                req_norm = normalize_phone(payload.patient_phone, clinic.default_country_code)
                stored_norm = (
                    normalize_phone(patient.phone, clinic.default_country_code)
                    if patient.phone
                    else None
                )
                if not phones_match(req_norm, stored_norm):
                    raise SharedPhoneConflictError(
                        code="PATIENT_IDENTITY_MISMATCH",
                        message="Submitted patient_phone does not match the selected patient_id.",
                        candidates=build_candidate_summaries([patient]),
                    )
        else:
            req_norm = normalize_phone(
                payload.patient_phone, clinic.default_country_code
            )
            if req_norm is not None and req_norm.phone_key:
                acquire_patient_phone_locks(
                    db,
                    clinic_id=clinic_id,
                    phone_keys=[req_norm.phone_key],
                )
            matches = list_active_patients_by_phone(
                db,
                clinic_id=clinic_id,
                normalized=req_norm,
                for_update=True,
            )
            req_name_norm = normalize_person_name(payload.patient_full_name)

            if not matches:
                patient = Patient(
                    clinic_id=clinic_id,
                    full_name=payload.patient_full_name or "",
                    phone=payload.patient_phone,
                    phone_e164=req_norm.phone_e164 if req_norm else None,
                    phone_digits=req_norm.phone_digits if req_norm else None,
                    is_active=True,
                )
                db.add(patient)
                db.flush()
            elif (
                len(matches) == 1
                and req_name_norm
                and normalize_person_name(matches[0].full_name) == req_name_norm
            ):
                patient = matches[0]
            elif payload.allow_shared_phone_create:
                patient = Patient(
                    clinic_id=clinic_id,
                    full_name=payload.patient_full_name or "",
                    phone=payload.patient_phone,
                    phone_e164=req_norm.phone_e164 if req_norm else None,
                    phone_digits=req_norm.phone_digits if req_norm else None,
                    shared_phone_authorized_by_user_id=actor_user_id,
                    shared_phone_authorized_by_api_key_id=None,
                    shared_phone_authorized_at=now_utc,
                    is_active=True,
                )
                db.add(patient)
                db.flush()
            elif len(matches) == 1:
                raise SharedPhoneConflictError(
                    code="PHONE_NAME_MISMATCH",
                    message=(
                        "An existing clinic patient uses this phone number with a different name. "
                        "Select the existing patient or confirm creating a separate family member."
                    ),
                    candidates=build_candidate_summaries(matches),
                )
            else:
                raise SharedPhoneConflictError(
                    code="AMBIGUOUS_PHONE_MATCH",
                    message=(
                        "Multiple clinic patients share this phone number. "
                        "Select the patient explicitly or confirm creating a separate family member."
                    ),
                    candidates=build_candidate_summaries(matches),
                )

        _validate_doctor_schedule_and_conflicts(
            db,
            clinic_id=clinic_id,
            clinic_timezone=clinic.timezone,
            doctor=doctor,
            starts_at=payload.starts_at,
            ends_at=payload.ends_at,
            patient_id=patient.id,
            allow_past_grace_minutes=10,
        )

        service_date = _service_date_for_start(payload.starts_at, clinic.timezone)
        token_number = _allocate_queue_token(
            db,
            clinic_id=clinic_id,
            doctor_id=doctor.id,
            service_date=service_date,
        )
        now_utc = datetime.now(timezone.utc)
        paid = payload.payment_status == PaymentStatus.PAID

        appointment = Appointment(
            clinic_id=clinic_id,
            patient_id=patient.id,
            doctor_id=doctor.id,
            starts_at=payload.starts_at,
            ends_at=payload.ends_at,
            status=AppointmentStatus.BOOKED.value,
            token_number=token_number,
            service_date=service_date,
            source=AppointmentSource.WALK_IN.value,
            fee_amount=payload.fee_amount,
            payment_status=payload.payment_status.value,
            payment_mode=payload.payment_mode.value,
            payment_collected_at=now_utc if paid else None,
            payment_collected_by_user_id=actor_user_id if paid else None,
            reason=payload.reason,
            created_by_user_id=actor_user_id,
            created_by_api_key_id=None,
        )
        db.add(appointment)
        db.commit()
        db.refresh(appointment)

        if webhook_out is not None:
            job = _build_webhook_job(
                clinic=clinic,
                event="appointment.created",
                appointment=appointment,
                patient=patient,
                doctor=doctor,
            )
            if job is not None:
                webhook_out.append(job)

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
        .options(
            joinedload(Appointment.patient),
            joinedload(Appointment.doctor)
            .joinedload(Doctor.membership)
            .joinedload(ClinicMembership.user),
        )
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
    starts_after: datetime | None = None,
    doctor_id: int | None = None,
    patient_id: int | None = None,
    status: AppointmentStatus | None = None,
    order: Literal["asc", "desc"] = "asc",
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
    if starts_after is not None:
        filters.append(Appointment.starts_at >= _as_utc(starts_after))
    if doctor_id is not None:
        filters.append(Appointment.doctor_id == doctor_id)
    if patient_id is not None:
        filters.append(Appointment.patient_id == patient_id)
    if status is not None:
        filters.append(Appointment.status == status.value)

    order_clauses = (
        (Appointment.starts_at.desc(), Appointment.id.desc())
        if order == "desc"
        else (Appointment.starts_at.asc(), Appointment.id.asc())
    )
    total = db.scalar(select(func.count(Appointment.id)).where(*filters)) or 0
    items = list(
        db.scalars(
            select(Appointment)
            .options(
                joinedload(Appointment.patient),
                joinedload(Appointment.doctor)
                .joinedload(Doctor.membership)
                .joinedload(ClinicMembership.user),
            )
            .where(*filters)
            .order_by(*order_clauses)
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
                lock_patients=schedule_changed,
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
                patient_id=appointment.patient_id,
                exclude_appointment_id=appointment.id,
            )
            appointment.doctor_id = target_doctor.id
            appointment.starts_at = new_starts_at
            appointment.ends_at = new_ends_at

            new_service_date = _service_date_for_start(new_starts_at, clinic.timezone)
            if (
                appointment.doctor_id != locked_current_doctor.id
                or new_service_date != appointment.service_date
                or appointment.token_number is None
            ):
                appointment.service_date = new_service_date
                appointment.token_number = _allocate_queue_token(
                    db,
                    clinic_id=clinic_id,
                    doctor_id=target_doctor.id,
                    service_date=new_service_date,
                )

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
    actor_membership: ClinicMembership | None,
    appointment_id: int,
    payload: AppointmentStatusUpdateRequest,
    clinic_id_override: int | None = None,
    webhook_out: list[dict[str, Any]] | None = None,
) -> Appointment:
    """Transition an appointment's status using Doctor -> Appointment lock order."""
    if actor_membership is not None:
        clinic_id = actor_membership.clinic_id
        actor_role: ClinicRole | str = ClinicRole(actor_membership.role)
        actor_membership_id: int | None = actor_membership.id
    elif clinic_id_override is not None:
        clinic_id = clinic_id_override
        actor_role = ClinicRole.RECEPTIONIST
        actor_membership_id = None
    else:
        raise ValueError("Either actor_membership or clinic_id_override must be provided.")

    def _run() -> Appointment:
        appointment, locked_doctor, _, clinic = _lock_appointment_with_doctors(
            db,
            clinic_id=clinic_id,
            appointment_id=appointment_id,
            require_usable_target=False,
        )
        if actor_membership_id is not None:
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

        patient = db.get(Patient, appointment.patient_id)
        appointment.status = payload.status.value
        db.commit()
        db.refresh(appointment)

        if webhook_out is not None and patient is not None:
            event_name = (
                "appointment.cancelled"
                if payload.status == AppointmentStatus.CANCELLED
                else "appointment.status_updated"
            )
            job = _build_webhook_job(
                clinic=clinic,
                event=event_name,
                appointment=appointment,
                patient=patient,
                doctor=locked_doctor,
                previous_status=current_status.value,
                new_status=payload.status.value,
            )
            if job is not None:
                webhook_out.append(job)

        return appointment

    return _execute_locked_write(db, _run)


def cancel_appointment(
    db: Session,
    *,
    actor_membership: ClinicMembership | None,
    appointment_id: int,
    clinic_id_override: int | None = None,
    webhook_out: list[dict[str, Any]] | None = None,
) -> Appointment:
    """Cancel an active appointment and release its scheduled time slot."""
    return update_appointment_status(
        db,
        actor_membership=actor_membership,
        appointment_id=appointment_id,
        payload=AppointmentStatusUpdateRequest(status=AppointmentStatus.CANCELLED),
        clinic_id_override=clinic_id_override,
        webhook_out=webhook_out,
    )


def collect_appointment_payment(
    db: Session,
    *,
    actor_membership: ClinicMembership,
    appointment_id: int,
    payload: CollectPaymentRequest,
) -> Appointment:
    """Record manual consultation fee payment for an appointment (owner/admin/receptionist only)."""
    clinic_id = actor_membership.clinic_id
    actor_user_id = actor_membership.user_id
    _ensure_management_for_payment(ClinicRole(actor_membership.role))

    def _run() -> Appointment:
        appointment, _, _, _ = _lock_appointment_with_doctors(
            db,
            clinic_id=clinic_id,
            appointment_id=appointment_id,
            require_usable_target=False,
        )
        current_status = AppointmentStatus(appointment.status)
        if current_status in (AppointmentStatus.CANCELLED, AppointmentStatus.NO_SHOW):
            raise AppointmentStateError(
                f"Cannot collect payment for an appointment with status '{current_status.value}'."
            )

        if PaymentStatus(appointment.payment_status) == PaymentStatus.PAID:
            same_mode = PaymentMode(appointment.payment_mode) == payload.payment_mode
            same_fee = (
                payload.fee_amount is None
                or Decimal(appointment.fee_amount) == payload.fee_amount
            )
            if same_mode and same_fee:
                return appointment
            raise AppointmentConflictError("Appointment fee has already been paid.")

        if payload.fee_amount is not None:
            appointment.fee_amount = payload.fee_amount
        appointment.payment_status = PaymentStatus.PAID.value
        appointment.payment_mode = payload.payment_mode.value
        appointment.payment_collected_at = datetime.now(timezone.utc)
        appointment.payment_collected_by_user_id = actor_user_id
        db.commit()
        db.refresh(appointment)
        return appointment

    return _execute_locked_write(db, _run)


def get_today_queue(
    db: Session,
    *,
    clinic_id: int,
    doctor_id: int | None = None,
) -> tuple[Clinic, date, list[Appointment]]:
    """Load clinic-local today's OPD queue ordered by token number and time without N+1 queries."""
    clinic = db.get(Clinic, clinic_id)
    if clinic is None:
        raise AppointmentStateError("Clinic not found.")
    clinic_tz = _resolve_clinic_zoneinfo(clinic.timezone)
    today_local = datetime.now(timezone.utc).astimezone(clinic_tz).date()
    day_start, day_end = _local_date_bounds_utc(today_local, clinic_tz)

    filters = [
        Appointment.clinic_id == clinic_id,
        or_(
            Appointment.service_date == today_local,
            (Appointment.starts_at >= day_start) & (Appointment.starts_at < day_end),
        ),
    ]
    if doctor_id is not None:
        filters.append(Appointment.doctor_id == doctor_id)

    stmt = (
        select(Appointment)
        .options(
            joinedload(Appointment.patient),
            joinedload(Appointment.doctor)
            .joinedload(Doctor.membership)
            .joinedload(ClinicMembership.user),
        )
        .where(*filters)
        .order_by(
            Appointment.token_number.is_(None),
            Appointment.token_number.asc(),
            Appointment.starts_at.asc(),
            Appointment.id.asc(),
        )
    )
    return clinic, today_local, list(db.scalars(stmt).all())


def _canonical_integration_request_hash(
    payload: IntegrationAppointmentCreateRequest,
) -> str:
    canonical_dict = {
        "patient_id": payload.patient_id,
        "doctor_id": payload.doctor_id,
        "starts_at": _as_utc(payload.starts_at).isoformat(),
        "ends_at": _as_utc(payload.ends_at).isoformat(),
        "reason": (payload.reason or "").strip() or None,
        "fee_amount": f"{Decimal(payload.fee_amount):.2f}",
    }
    serialized = json.dumps(canonical_dict, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def create_integration_appointment_idempotent(
    db: Session,
    *,
    api_key: ApiKey,
    idempotency_key: str,
    payload: IntegrationAppointmentCreateRequest,
    webhook_out: list[dict[str, Any]] | None = None,
) -> tuple[int, dict[str, Any], bool]:
    """Transactionally execute idempotent integration booking with race protection.

    Returns (http_status, response_dict, is_replay).
    """
    clinic_id = api_key.clinic_id
    req_hash = _canonical_integration_request_hash(payload)
    now_utc = datetime.now(timezone.utc)

    def _build_response_dict(appt: Appointment, patient: Patient, doctor: Doctor) -> dict[str, Any]:
        doc_user = doctor.membership.user if doctor.membership is not None else None
        resp = AppointmentResponse.from_appointment(appt)
        return {
            "id": resp.id,
            "clinic_id": resp.clinic_id,
            "patient_id": resp.patient_id,
            "patient_name": patient.full_name,
            "patient_phone": patient.phone,
            "doctor_id": resp.doctor_id,
            "doctor_name": doc_user.full_name if doc_user is not None else f"Doctor #{doctor.id}",
            "doctor_specialization": doctor.specialty,
            "starts_at": resp.starts_at.isoformat(),
            "ends_at": resp.ends_at.isoformat(),
            "service_date": resp.service_date.isoformat() if resp.service_date else None,
            "token_number": resp.token_number,
            "status": resp.status.value,
            "source": resp.source.value,
            "fee_amount": f"{Decimal(resp.fee_amount):.2f}",
            "payment_status": resp.payment_status.value,
            "payment_mode": resp.payment_mode.value,
            "reason": resp.reason,
        }

    def _resolve_existing() -> tuple[int, dict[str, Any], bool] | None:
        existing = db.scalar(
            select(IdempotencyKey).where(
                IdempotencyKey.clinic_id == clinic_id,
                IdempotencyKey.idempotency_key == idempotency_key,
            )
        )
        if existing is None:
            return None
        exp = _as_utc(existing.expires_at)
        if exp <= now_utc:
            db.delete(existing)
            db.flush()
            return None
        if existing.request_hash != req_hash:
            raise IdempotencyConflictError(
                "Idempotency-Key was already used with a different booking payload."
            )
        return existing.response_status, json.loads(existing.response_body), True

    replay = _resolve_existing()
    if replay is not None:
        return replay

    for attempt in range(1, _MAX_LOCK_RETRY_ATTEMPTS + 1):
        try:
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
            clinic = doctor.clinic

            create_req = AppointmentCreateRequest(
                patient_id=payload.patient_id,
                doctor_id=payload.doctor_id,
                starts_at=payload.starts_at,
                ends_at=payload.ends_at,
                reason=payload.reason,
                source=AppointmentSource.WHATSAPP,
                fee_amount=payload.fee_amount,
                payment_status=PaymentStatus.UNPAID,
                payment_mode=PaymentMode.NONE,
            )
            _validate_doctor_schedule_and_conflicts(
                db,
                clinic_id=clinic_id,
                clinic_timezone=clinic.timezone,
                doctor=doctor,
                starts_at=create_req.starts_at,
                ends_at=create_req.ends_at,
                patient_id=patient.id,
            )

            service_date = _service_date_for_start(create_req.starts_at, clinic.timezone)
            token_number = _allocate_queue_token(
                db,
                clinic_id=clinic_id,
                doctor_id=doctor.id,
                service_date=service_date,
            )
            appointment = Appointment(
                clinic_id=clinic_id,
                patient_id=patient.id,
                doctor_id=doctor.id,
                starts_at=create_req.starts_at,
                ends_at=create_req.ends_at,
                status=AppointmentStatus.BOOKED.value,
                token_number=token_number,
                service_date=service_date,
                source=AppointmentSource.WHATSAPP.value,
                fee_amount=create_req.fee_amount,
                payment_status=PaymentStatus.UNPAID.value,
                payment_mode=PaymentMode.NONE.value,
                reason=create_req.reason,
                created_by_user_id=api_key.created_by_user_id,
                created_by_api_key_id=api_key.id,
            )
            db.add(appointment)
            db.flush()

            body_dict = _build_response_dict(appointment, patient, doctor)
            idem_row = IdempotencyKey(
                clinic_id=clinic_id,
                idempotency_key=idempotency_key,
                request_hash=req_hash,
                response_status=201,
                response_body=json.dumps(body_dict, sort_keys=True),
                appointment_id=appointment.id,
                expires_at=now_utc + timedelta(hours=_IDEMPOTENCY_TTL_HOURS),
            )
            db.add(idem_row)
            db.commit()

            if webhook_out is not None:
                job = _build_webhook_job(
                    clinic=clinic,
                    event="appointment.created",
                    appointment=appointment,
                    patient=patient,
                    doctor=doctor,
                )
                if job is not None:
                    webhook_out.append(job)

            return 201, body_dict, False
        except IntegrityError:
            db.rollback()
            concurrent_replay = _resolve_existing()
            if concurrent_replay is not None:
                return concurrent_replay
            raise
        except OperationalError as exc:
            db.rollback()
            if is_mysql_deadlock_error(exc) and attempt < _MAX_LOCK_RETRY_ATTEMPTS:
                continue
            raise
        except Exception:
            db.rollback()
            raise

    raise RuntimeError("Unreachable idempotent booking retry exit.")
