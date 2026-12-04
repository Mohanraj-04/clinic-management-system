from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.patient import Patient
from app.schemas.patient import PatientCreateRequest, PatientUpdateRequest


class PatientNotFoundError(Exception):
    """Raised when a patient does not exist in the specified clinic."""

    def __init__(self) -> None:
        super().__init__("Patient not found.")


class InactivePatientError(Exception):
    """Raised when attempting an invalid operation on an inactive patient."""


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


def get_patient(
    db: Session,
    *,
    clinic_id: int,
    patient_id: int,
    for_update: bool = False,
) -> Patient:
    """Retrieve a single patient strictly scoped to clinic_id."""
    stmt = select(Patient).where(
        Patient.id == patient_id,
        Patient.clinic_id == clinic_id,
    )
    if for_update:
        stmt = stmt.execution_options(populate_existing=True).with_for_update()
    patient = db.scalar(stmt)
    if patient is None:
        raise PatientNotFoundError()
    return patient


def create_patient(
    db: Session,
    *,
    clinic_id: int,
    payload: PatientCreateRequest,
) -> Patient:
    """Create a new patient record inside the specified clinic."""
    patient = Patient(
        clinic_id=clinic_id,
        full_name=payload.full_name,
        email=str(payload.email) if payload.email is not None else None,
        phone=payload.phone,
        date_of_birth=payload.date_of_birth,
    )
    db.add(patient)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(patient)
    return patient


def _get_locked_patient(db: Session, *, clinic_id: int, patient_id: int) -> Patient:
    return get_patient(db, clinic_id=clinic_id, patient_id=patient_id, for_update=True)


def update_patient(
    db: Session,
    *,
    clinic_id: int,
    patient_id: int,
    payload: PatientUpdateRequest,
) -> Patient:
    """Apply partial updates to an active clinic patient record."""
    try:
        patient = _get_locked_patient(db, clinic_id=clinic_id, patient_id=patient_id)
        if not patient.is_active:
            raise InactivePatientError("Cannot update an inactive patient.")

        updates = payload.model_dump(exclude_unset=True)
        if "email" in updates and updates["email"] is not None:
            updates["email"] = str(updates["email"])

        for field, value in updates.items():
            setattr(patient, field, value)

        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(patient)
    return patient


def deactivate_patient(
    db: Session,
    *,
    clinic_id: int,
    patient_id: int,
) -> Patient:
    """Soft-deactivate a clinic patient record without deleting it."""
    try:
        patient = _get_locked_patient(db, clinic_id=clinic_id, patient_id=patient_id)
        if not patient.is_active:
            raise InactivePatientError("Patient is already inactive.")

        patient.is_active = False
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(patient)
    return patient
