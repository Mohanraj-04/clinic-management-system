from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TypeVar

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.phone import (
    NormalizedPhone,
    build_phone_search_digit_prefixes,
    extract_ascii_digits,
    normalize_phone,
)
from app.models.clinic import Clinic
from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.models.patient import Patient
from app.models.patient_phone_lock import PatientPhoneLock
from app.schemas.patient import PatientCreateRequest, PatientUpdateRequest
from app.services.clinic_membership_service import (
    is_mysql_deadlock_error,
    lock_active_clinic_shared,
)

_MAX_PATIENT_LOCK_RETRY_ATTEMPTS = 3
_T = TypeVar("_T")


class PatientNotFoundError(Exception):
    """Raised when a patient does not exist in the specified clinic."""

    def __init__(self) -> None:
        super().__init__("Patient not found.")


class InactivePatientError(Exception):
    """Raised when attempting an invalid operation on an inactive patient."""


class SharedPhonePermissionError(Exception):
    """Raised when the caller lacks permission to authorize shared-phone records."""


@dataclass
class PatientCandidateSummary:
    """Minimal identity fields safe to expose for disambiguation."""

    id: int
    full_name: str
    birth_year: int | None = None


class SharedPhoneConflictError(Exception):
    """Raised when phone resolution or shared-phone confirmation requires explicit action."""

    def __init__(
        self,
        *,
        code: str,
        message: str,
        candidates: list[PatientCandidateSummary],
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.candidates = candidates


class _StalePatientPhoneError(Exception):
    """Internal signal when a patient's phone key changed between discovery and lock."""


def _execute_patient_write(db: Session, operation: Callable[[], _T]) -> _T:
    """Run a locked patient write transaction with rollback and bounded deadlock retries."""
    for attempt in range(1, _MAX_PATIENT_LOCK_RETRY_ATTEMPTS + 1):
        try:
            return operation()
        except _StalePatientPhoneError:
            db.rollback()
            if attempt == _MAX_PATIENT_LOCK_RETRY_ATTEMPTS:
                raise
        except OperationalError as exc:
            db.rollback()
            if is_mysql_deadlock_error(exc) and attempt < _MAX_PATIENT_LOCK_RETRY_ATTEMPTS:
                continue
            raise
        except Exception:
            db.rollback()
            raise
    raise RuntimeError("Unreachable patient lock retry exit.")


def _phone_key_from_patient(patient: Patient) -> str | None:
    if patient.phone_e164:
        return f"e164:{patient.phone_e164}"
    if patient.phone_digits:
        return f"digits:{patient.phone_digits}"
    return None


def acquire_patient_phone_locks(
    db: Session,
    *,
    clinic_id: int,
    phone_keys: list[str] | set[str],
) -> None:
    """Acquire clinic-scoped phone lock rows in deterministic ascending key order."""
    ordered_keys = sorted({k for k in phone_keys if k})
    for phone_key in ordered_keys:
        stmt = (
            select(PatientPhoneLock)
            .where(
                PatientPhoneLock.clinic_id == clinic_id,
                PatientPhoneLock.phone_key == phone_key,
            )
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        lock_row = db.scalar(stmt)
        if lock_row is None:
            try:
                with db.begin_nested():
                    db.add(
                        PatientPhoneLock(
                            clinic_id=clinic_id,
                            phone_key=phone_key,
                        )
                    )
                    db.flush()
            except IntegrityError:
                pass
            db.scalar(stmt)


def _phone_match_clause(normalized: NormalizedPhone):
    """Enforce strict partition: E.164 vs E.164 OR unresolved vs unresolved only."""
    if normalized.phone_e164 is not None:
        return Patient.phone_e164 == normalized.phone_e164
    return (Patient.phone_e164.is_(None)) & (
        Patient.phone_digits == normalized.phone_digits
    )


def list_active_patients_by_phone(
    db: Session,
    *,
    clinic_id: int,
    normalized: NormalizedPhone | None,
    for_update: bool = False,
    exclude_patient_id: int | None = None,
) -> list[Patient]:
    """Indexed lookup of active clinic patients matching a normalized phone identity."""
    if normalized is None or not normalized.phone_digits:
        return []

    stmt = (
        select(Patient)
        .where(
            Patient.clinic_id == clinic_id,
            Patient.is_active.is_(True),
            _phone_match_clause(normalized),
        )
        .order_by(Patient.id.asc())
    )
    if exclude_patient_id is not None:
        stmt = stmt.where(Patient.id != exclude_patient_id)
    if for_update:
        stmt = stmt.execution_options(populate_existing=True).with_for_update()
    return list(db.scalars(stmt).all())


def build_candidate_summaries(patients: list[Patient]) -> list[PatientCandidateSummary]:
    """Return minimal identity candidates (id, full_name, birth_year) without extra PII."""
    return [
        PatientCandidateSummary(
            id=p.id,
            full_name=p.full_name,
            birth_year=p.date_of_birth.year if p.date_of_birth else None,
        )
        for p in patients
    ]


def list_patients(db: Session, *, clinic_id: int) -> list[Patient]:
    """List active patients belonging to a clinic."""
    stmt = (
        select(Patient)
        .where(
            Patient.clinic_id == clinic_id,
            Patient.is_active.is_(True),
        )
        .order_by(Patient.id.asc())
    )
    return list(db.scalars(stmt).all())


def _escape_like_pattern(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_patients_paginated(
    db: Session,
    *,
    clinic_id: int,
    q: str | None = None,
    limit: int = 25,
    offset: int = 0,
) -> tuple[list[Patient], int]:
    """Clinic-scoped paginated search across name, email, and normalized phone indexes."""
    filters = [
        Patient.clinic_id == clinic_id,
        Patient.is_active.is_(True),
    ]
    cleaned_q = (q or "").strip()
    if cleaned_q:
        escaped = _escape_like_pattern(cleaned_q)
        digits = extract_ascii_digits(cleaned_q)
        default_country_code = db.scalar(
            select(Clinic.default_country_code).where(Clinic.id == clinic_id)
        )
        e164_prefixes, digit_prefixes = build_phone_search_digit_prefixes(
            cleaned_q,
            default_country_code,
        )
        if digits and cleaned_q.lstrip("+").replace(" ", "").replace("-", "").isdigit():
            phone_filters = [
                Patient.phone_digits.like(f"{prefix}%", escape="\\")
                for prefix in digit_prefixes
            ] + [
                Patient.phone_e164.like(f"{prefix}%", escape="\\")
                for prefix in e164_prefixes
            ]
            filters.append(or_(*phone_filters))
        else:
            name_pattern = f"{escaped}%"
            sub_clauses = [
                Patient.full_name.ilike(name_pattern, escape="\\"),
                Patient.email.ilike(name_pattern, escape="\\"),
            ]
            if len(digits) >= 3:
                sub_clauses.extend(
                    Patient.phone_digits.like(f"{prefix}%", escape="\\")
                    for prefix in digit_prefixes
                )
            filters.append(or_(*sub_clauses))

    total = db.scalar(select(func.count(Patient.id)).where(*filters)) or 0
    items = list(
        db.scalars(
            select(Patient)
            .where(*filters)
            .order_by(Patient.id.asc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return items, total


def find_active_patient_by_phone(
    db: Session,
    *,
    clinic_id: int,
    phone: str,
) -> Patient | None:
    """Return a single unambiguous active patient matching normalized phone, else None."""
    clinic = db.get(Clinic, clinic_id)
    if clinic is None:
        return None
    normalized = normalize_phone(phone, clinic.default_country_code)
    matches = list_active_patients_by_phone(
        db,
        clinic_id=clinic_id,
        normalized=normalized,
    )
    if len(matches) == 1:
        return matches[0]
    return None


def get_patient(
    db: Session,
    *,
    clinic_id: int,
    patient_id: int,
    for_update: bool = False,
) -> Patient:
    """Retrieve a single patient strictly scoped to clinic_id."""
    stmt = (
        select(Patient)
        .where(
            Patient.id == patient_id,
            Patient.clinic_id == clinic_id,
        )
        .execution_options(populate_existing=True)
    )
    if for_update:
        stmt = stmt.with_for_update()
    patient = db.scalar(stmt)
    if patient is None:
        raise PatientNotFoundError()
    return patient


def _ensure_shared_phone_role(actor_membership: ClinicMembership | None) -> None:
    if actor_membership is None:
        return
    if ClinicRole(actor_membership.role) not in (
        ClinicRole.OWNER,
        ClinicRole.ADMIN,
        ClinicRole.RECEPTIONIST,
    ):
        raise SharedPhonePermissionError(
            "Only owner, admin, or receptionist roles can authorize shared-phone patient records."
        )


def create_patient(
    db: Session,
    *,
    clinic_id: int,
    payload: PatientCreateRequest,
    actor_user_id: int | None = None,
    actor_api_key_id: int | None = None,
    allow_shared_phone_create: bool | None = None,
) -> Patient:
    """Create a patient inside an active clinic using phone-lock serialization."""
    confirm_shared = (
        payload.allow_shared_phone_create
        if allow_shared_phone_create is None
        else allow_shared_phone_create
    )

    def _run() -> Patient:
        clinic = lock_active_clinic_shared(db, clinic_id=clinic_id)
        normalized = normalize_phone(payload.phone, clinic.default_country_code)
        now_utc = datetime.now(timezone.utc)
        shared_matches: list[Patient] = []

        if normalized is not None and normalized.phone_key:
            acquire_patient_phone_locks(
                db,
                clinic_id=clinic_id,
                phone_keys=[normalized.phone_key],
            )
            shared_matches = list_active_patients_by_phone(
                db,
                clinic_id=clinic_id,
                normalized=normalized,
                for_update=True,
            )
            if shared_matches and not confirm_shared:
                raise SharedPhoneConflictError(
                    code="SHARED_PHONE_CONFIRMATION_REQUIRED",
                    message=(
                        "An active patient in this clinic already uses this phone number. "
                        "Confirm creating a separate family member record."
                    ),
                    candidates=build_candidate_summaries(shared_matches),
                )

        authorized_shared = bool(shared_matches and confirm_shared)
        patient = Patient(
            clinic_id=clinic_id,
            full_name=payload.full_name,
            email=str(payload.email) if payload.email is not None else None,
            phone=payload.phone,
            phone_e164=normalized.phone_e164 if normalized else None,
            phone_digits=normalized.phone_digits if normalized else None,
            date_of_birth=payload.date_of_birth,
            shared_phone_authorized_by_user_id=(
                actor_user_id if authorized_shared else None
            ),
            shared_phone_authorized_by_api_key_id=(
                actor_api_key_id if authorized_shared else None
            ),
            shared_phone_authorized_at=(now_utc if authorized_shared else None),
        )
        db.add(patient)
        db.commit()
        db.refresh(patient)
        return patient

    return _execute_patient_write(db, _run)


def _get_locked_patient(db: Session, *, clinic_id: int, patient_id: int) -> Patient:
    return get_patient(db, clinic_id=clinic_id, patient_id=patient_id, for_update=True)


def update_patient(
    db: Session,
    *,
    clinic_id: int,
    patient_id: int,
    payload: PatientUpdateRequest,
    actor_membership: ClinicMembership | None = None,
) -> Patient:
    """Apply partial updates to an active patient using sorted multi-key phone locking."""
    updates = payload.model_dump(exclude_unset=True)
    confirm_shared = bool(updates.pop("allow_shared_phone_create", False))
    phone_changing = "phone" in updates

    def _run() -> Patient:
        discovered_old_key: str | None = None
        if phone_changing:
            discovered = db.scalar(
                select(Patient)
                .where(Patient.id == patient_id, Patient.clinic_id == clinic_id)
            )
            if discovered is None:
                raise PatientNotFoundError()
            discovered_old_key = _phone_key_from_patient(discovered)

        clinic = lock_active_clinic_shared(db, clinic_id=clinic_id)
        new_norm = (
            normalize_phone(updates["phone"], clinic.default_country_code)
            if phone_changing
            else None
        )
        new_key = new_norm.phone_key if new_norm is not None else None

        if phone_changing:
            keys_to_lock = {
                k for k in (discovered_old_key, new_key) if k is not None
            }
            if keys_to_lock:
                acquire_patient_phone_locks(
                    db,
                    clinic_id=clinic_id,
                    phone_keys=keys_to_lock,
                )

        patient = _get_locked_patient(db, clinic_id=clinic_id, patient_id=patient_id)
        if not patient.is_active:
            raise InactivePatientError("Cannot update an inactive patient.")

        if phone_changing:
            actual_old_key = _phone_key_from_patient(patient)
            if actual_old_key != discovered_old_key:
                raise _StalePatientPhoneError()

            identity_changed = (
                new_key != actual_old_key and updates["phone"] != patient.phone
            )
            shared_matches: list[Patient] = []
            if identity_changed and new_norm is not None and new_norm.phone_key:
                shared_matches = list_active_patients_by_phone(
                    db,
                    clinic_id=clinic_id,
                    normalized=new_norm,
                    for_update=True,
                    exclude_patient_id=patient.id,
                )
            if shared_matches and not confirm_shared:
                raise SharedPhoneConflictError(
                    code="SHARED_PHONE_CONFIRMATION_REQUIRED",
                    message=(
                        "Another active patient already uses this phone number. "
                        "Confirm sharing this phone across family members."
                    ),
                    candidates=build_candidate_summaries(shared_matches),
                )
            if shared_matches and confirm_shared:
                _ensure_shared_phone_role(actor_membership)
                patient.shared_phone_authorized_by_user_id = (
                    actor_membership.user_id if actor_membership else None
                )
                patient.shared_phone_authorized_by_api_key_id = None
                patient.shared_phone_authorized_at = datetime.now(timezone.utc)

            patient.phone_e164 = new_norm.phone_e164 if new_norm else None
            patient.phone_digits = new_norm.phone_digits if new_norm else None

        if "email" in updates and updates["email"] is not None:
            updates["email"] = str(updates["email"])

        for field, value in updates.items():
            setattr(patient, field, value)

        db.commit()
        db.refresh(patient)
        return patient

    try:
        return _execute_patient_write(db, _run)
    except _StalePatientPhoneError as exc:
        raise SharedPhoneConflictError(
            code="CONCURRENT_PHONE_UPDATE",
            message="Patient phone number changed concurrently; please retry.",
            candidates=[],
        ) from exc


def deactivate_patient(
    db: Session,
    *,
    clinic_id: int,
    patient_id: int,
) -> Patient:
    """Soft-deactivate a clinic patient record under phone-lock + patient row lock."""

    def _run() -> Patient:
        discovered = db.scalar(
            select(Patient).where(Patient.id == patient_id, Patient.clinic_id == clinic_id)
        )
        if discovered is None:
            raise PatientNotFoundError()
        discovered_old_key = _phone_key_from_patient(discovered)

        lock_active_clinic_shared(db, clinic_id=clinic_id)
        if discovered_old_key is not None:
            acquire_patient_phone_locks(
                db,
                clinic_id=clinic_id,
                phone_keys=[discovered_old_key],
            )

        patient = _get_locked_patient(db, clinic_id=clinic_id, patient_id=patient_id)
        if _phone_key_from_patient(patient) != discovered_old_key:
            raise _StalePatientPhoneError()
        if not patient.is_active:
            raise InactivePatientError("Patient is already inactive.")

        patient.is_active = False
        db.commit()
        db.refresh(patient)
        return patient

    try:
        return _execute_patient_write(db, _run)
    except _StalePatientPhoneError as exc:
        raise InactivePatientError(
            "Patient record changed concurrently while deactivating; please retry."
        ) from exc
