from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Header,
    HTTPException,
    Path,
    Query,
    Request,
    status,
)
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.phone import normalize_phone
from app.core.rate_limit import enforce_integration_rate_limit
from app.db.session import get_db
from app.dependencies import require_api_key_scopes
from app.models.api_key import ApiKey, ApiKeyScope
from app.models.appointment import BLOCKING_APPOINTMENT_STATUSES, Appointment
from app.models.doctor import Doctor
from app.models.patient import Patient
from app.schemas.integration import (
    IntegrationAppointmentCreateRequest,
    IntegrationAppointmentResponse,
    IntegrationDoctorAvailabilityResponse,
    IntegrationPatientCreateRequest,
    IntegrationPatientLookupResponse,
    IntegrationPatientResponse,
)
from app.schemas.patient import PatientCreateRequest, _validate_phone_format
from app.services.appointment_service import (
    AppointmentConflictError,
    AppointmentNotFoundError,
    AppointmentPermissionError,
    AppointmentStateError,
    IdempotencyConflictError,
    _as_utc,
    _local_date_bounds_utc,
    cancel_appointment,
    create_integration_appointment_idempotent,
    get_appointment,
)
from app.services.clinic_membership_service import InactiveClinicError
from app.services.doctor_schedule_service import (
    list_doctor_availability,
    list_doctor_time_off,
)
from app.services.doctor_service import (
    DoctorNotFoundError,
    InactiveDoctorError,
    InvalidDoctorMembershipError,
    get_doctor,
    list_doctors,
)
from app.services.patient_service import (
    InactivePatientError,
    PatientNotFoundError,
    SharedPhoneConflictError,
    create_patient,
    list_active_patients_by_phone,
)
from app.services.webhook_service import dispatch_webhook_background

router = APIRouter(
    prefix="/integrations",
    tags=["External Integrations"],
)

_INTEGRATION_ERROR_MAP: dict[type[Exception], int] = {
    AppointmentNotFoundError: status.HTTP_404_NOT_FOUND,
    DoctorNotFoundError: status.HTTP_404_NOT_FOUND,
    PatientNotFoundError: status.HTTP_404_NOT_FOUND,
    AppointmentPermissionError: status.HTTP_403_FORBIDDEN,
    InactiveClinicError: status.HTTP_403_FORBIDDEN,
    AppointmentConflictError: status.HTTP_409_CONFLICT,
    AppointmentStateError: status.HTTP_409_CONFLICT,
    InactivePatientError: status.HTTP_409_CONFLICT,
    InactiveDoctorError: status.HTTP_409_CONFLICT,
    InvalidDoctorMembershipError: status.HTTP_409_CONFLICT,
    IdempotencyConflictError: status.HTTP_409_CONFLICT,
}


def _raise_integration_api_error(exc: Exception) -> None:
    code = _INTEGRATION_ERROR_MAP.get(type(exc))
    if code is None:
        raise exc
    raise HTTPException(status_code=code, detail=str(exc)) from exc


def _compute_available_slots_for_date(
    db: Session,
    *,
    clinic_id: int,
    clinic_timezone: str,
    doctor: Doctor,
    target_date: date,
    availability: list,
    time_off: list,
) -> list[dict[str, str]]:
    """Compute discrete non-overlapping open slots for target_date in clinic timezone."""
    for entry in time_off:
        if entry.is_active and entry.start_date <= target_date <= entry.end_date:
            return []

    clinic_tz = ZoneInfo(clinic_timezone)
    day_of_week = target_date.weekday()
    periods = [p for p in availability if p.is_active and p.day_of_week == day_of_week]
    if not periods:
        return []

    day_start, day_end = _local_date_bounds_utc(target_date, clinic_tz)
    busy_rows = list(
        db.scalars(
            select(Appointment).where(
                Appointment.clinic_id == clinic_id,
                Appointment.doctor_id == doctor.id,
                Appointment.status.in_(BLOCKING_APPOINTMENT_STATUSES),
                Appointment.starts_at < day_end,
                Appointment.ends_at > day_start,
            )
        ).all()
    )
    busy_intervals = [(_as_utc(b.starts_at), _as_utc(b.ends_at)) for b in busy_rows]

    duration = timedelta(minutes=doctor.consultation_duration_minutes)
    now_utc = datetime.now(timezone.utc)
    open_slots: list[dict[str, str]] = []

    for period in sorted(periods, key=lambda p: p.start_time):
        window_start_local = datetime.combine(target_date, period.start_time, tzinfo=clinic_tz)
        window_end_local = datetime.combine(target_date, period.end_time, tzinfo=clinic_tz)
        cursor_utc = window_start_local.astimezone(timezone.utc)
        window_end_utc = window_end_local.astimezone(timezone.utc)

        while cursor_utc + duration <= window_end_utc:
            slot_end_utc = cursor_utc + duration
            if cursor_utc > now_utc and not any(
                cursor_utc < b_end and slot_end_utc > b_start
                for b_start, b_end in busy_intervals
            ):
                open_slots.append(
                    {
                        "starts_at": cursor_utc.isoformat(),
                        "ends_at": slot_end_utc.isoformat(),
                        "local_start": cursor_utc.astimezone(clinic_tz).isoformat(),
                        "local_end": slot_end_utc.astimezone(clinic_tz).isoformat(),
                    }
                )
            cursor_utc = slot_end_utc

    return open_slots


@router.get(
    "/availability",
    response_model=list[IntegrationDoctorAvailabilityResponse],
    status_code=status.HTTP_200_OK,
)
def integration_get_availability(
    doctor_id: int | None = Query(default=None, gt=0),
    target_date: date | None = Query(default=None, alias="date"),
    api_key: ApiKey = Depends(require_api_key_scopes(ApiKeyScope.AVAILABILITY_READ)),
    db: Session = Depends(get_db),
) -> list[IntegrationDoctorAvailabilityResponse]:
    """Retrieve active doctor availability (and optionally open slots for a date) scoped to API key clinic."""
    clinic = api_key.clinic
    if doctor_id is not None:
        try:
            doctors = [get_doctor(db, clinic_id=clinic.id, doctor_id=doctor_id)]
        except DoctorNotFoundError as exc:
            _raise_integration_api_error(exc)
    else:
        doctors = list_doctors(db, clinic_id=clinic.id)

    results: list[IntegrationDoctorAvailabilityResponse] = []
    for doc in doctors:
        if not doc.is_active:
            continue
        availability = list_doctor_availability(db, clinic_id=clinic.id, doctor_id=doc.id)
        time_off = list_doctor_time_off(db, clinic_id=clinic.id, doctor_id=doc.id)
        slots = (
            _compute_available_slots_for_date(
                db,
                clinic_id=clinic.id,
                clinic_timezone=clinic.timezone,
                doctor=doc,
                target_date=target_date,
                availability=availability,
                time_off=time_off,
            )
            if target_date is not None
            else None
        )
        doc_user = doc.membership.user if doc.membership else None
        results.append(
            IntegrationDoctorAvailabilityResponse(
                doctor_id=doc.id,
                doctor_name=doc_user.full_name if doc_user else f"Doctor #{doc.id}",
                specialty=doc.specialty,
                consultation_duration_minutes=doc.consultation_duration_minutes,
                clinic_timezone=clinic.timezone,
                weekly_hours=[
                    {
                        "day_of_week": item.day_of_week,
                        "start_time": item.start_time.isoformat(),
                        "end_time": item.end_time.isoformat(),
                    }
                    for item in availability
                    if item.is_active
                ],
                time_off_dates=[
                    {
                        "start_date": item.start_date.isoformat(),
                        "end_date": item.end_date.isoformat(),
                    }
                    for item in time_off
                    if item.is_active
                ],
                available_slots=slots,
            )
        )

    return results


@router.get(
    "/patients/by-phone",
    response_model=IntegrationPatientResponse,
    status_code=status.HTTP_200_OK,
)
def integration_find_patient_by_phone(
    request: Request,
    phone: str = Query(..., min_length=7, max_length=50),
    api_key: ApiKey = Depends(require_api_key_scopes(ApiKeyScope.PATIENTS_READ)),
    db: Session = Depends(get_db),
) -> IntegrationPatientResponse:
    """Look up an active clinic patient by normalized phone number."""
    enforce_integration_rate_limit(
        request,
        bucket_name="patients_read",
        clinic_id=api_key.clinic_id,
        api_key_id=api_key.id,
    )
    cleaned_phone = phone.strip()
    try:
        _validate_phone_format(cleaned_phone)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    normalized = normalize_phone(cleaned_phone, api_key.clinic.default_country_code)
    matches = list_active_patients_by_phone(
        db,
        clinic_id=api_key.clinic_id,
        normalized=normalized,
    )
    if not matches:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patient not found.",
        )
    if len(matches) > 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "AMBIGUOUS_PHONE_MATCH",
                "message": "Multiple clinic patients share this phone number; specify patient_id.",
                "candidates": [
                    {"id": p.id, "full_name": p.full_name} for p in matches
                ],
            },
        )
    return IntegrationPatientResponse.from_patient(matches[0])


@router.get(
    "/patients/lookup",
    response_model=IntegrationPatientLookupResponse,
    status_code=status.HTTP_200_OK,
)
def integration_lookup_patients_by_phone(
    request: Request,
    phone: str = Query(..., min_length=7, max_length=50),
    api_key: ApiKey = Depends(require_api_key_scopes(ApiKeyScope.PATIENTS_READ)),
    db: Session = Depends(get_db),
) -> IntegrationPatientLookupResponse:
    """List active clinic patients matching a normalized phone number (supports shared family phones)."""
    enforce_integration_rate_limit(
        request,
        bucket_name="patients_read",
        clinic_id=api_key.clinic_id,
        api_key_id=api_key.id,
    )
    cleaned_phone = phone.strip()
    try:
        _validate_phone_format(cleaned_phone)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    normalized = normalize_phone(cleaned_phone, api_key.clinic.default_country_code)
    matches = list_active_patients_by_phone(
        db,
        clinic_id=api_key.clinic_id,
        normalized=normalized,
    )
    return IntegrationPatientLookupResponse(
        matches=[IntegrationPatientResponse.from_patient(item) for item in matches]
    )


@router.post(
    "/patients",
    response_model=IntegrationPatientResponse,
    status_code=status.HTTP_201_CREATED,
)
def integration_create_patient(
    request: Request,
    payload: IntegrationPatientCreateRequest,
    api_key: ApiKey = Depends(require_api_key_scopes(ApiKeyScope.PATIENTS_WRITE)),
    db: Session = Depends(get_db),
) -> IntegrationPatientResponse:
    """Register a patient inside the API key's clinic."""
    enforce_integration_rate_limit(
        request,
        bucket_name="patients_write",
        clinic_id=api_key.clinic_id,
        api_key_id=api_key.id,
    )
    try:
        patient = create_patient(
            db,
            clinic_id=api_key.clinic_id,
            payload=PatientCreateRequest(
                full_name=payload.full_name,
                phone=payload.phone,
                allow_shared_phone_create=payload.allow_shared_phone_create,
            ),
            actor_api_key_id=api_key.id,
        )
    except InactiveClinicError as exc:
        _raise_integration_api_error(exc)
    except SharedPhoneConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": exc.code,
                "message": exc.message,
                "candidates": [
                    {"id": c.id, "full_name": c.full_name} for c in exc.candidates
                ],
            },
        ) from exc
    return IntegrationPatientResponse.from_patient(patient)


@router.post(
    "/appointments",
    response_model=IntegrationAppointmentResponse,
    status_code=status.HTTP_201_CREATED,
)
def integration_book_appointment(
    payload: IntegrationAppointmentCreateRequest,
    background_tasks: BackgroundTasks,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=1, max_length=128),
    api_key: ApiKey = Depends(require_api_key_scopes(ApiKeyScope.APPOINTMENTS_WRITE)),
    db: Session = Depends(get_db),
) -> IntegrationAppointmentResponse:
    """Idempotently book a clinic appointment with queue token allocation."""
    webhook_jobs: list[dict[str, Any]] = []
    try:
        _, body_dict, is_replay = create_integration_appointment_idempotent(
            db,
            api_key=api_key,
            idempotency_key=idempotency_key.strip(),
            payload=payload,
            webhook_out=webhook_jobs,
        )
    except (
        AppointmentConflictError,
        AppointmentStateError,
        AppointmentPermissionError,
        DoctorNotFoundError,
        PatientNotFoundError,
        InactiveClinicError,
        InactivePatientError,
        InactiveDoctorError,
        InvalidDoctorMembershipError,
        IdempotencyConflictError,
    ) as exc:
        _raise_integration_api_error(exc)

    if not is_replay:
        for job in webhook_jobs:
            background_tasks.add_task(dispatch_webhook_background, **job)

    return IntegrationAppointmentResponse.model_validate(body_dict)


@router.get(
    "/appointments/{appointment_id}",
    response_model=IntegrationAppointmentResponse,
    status_code=status.HTTP_200_OK,
)
def integration_get_appointment(
    appointment_id: int = Path(..., gt=0),
    api_key: ApiKey = Depends(require_api_key_scopes(ApiKeyScope.APPOINTMENTS_READ)),
    db: Session = Depends(get_db),
) -> IntegrationAppointmentResponse:
    """Look up a clinic appointment strictly scoped to the API key clinic."""
    try:
        appt = get_appointment(
            db,
            clinic_id=api_key.clinic_id,
            appointment_id=appointment_id,
        )
    except AppointmentNotFoundError as exc:
        _raise_integration_api_error(exc)

    patient = db.get(Patient, appt.patient_id)
    doctor = db.scalar(
        select(Doctor)
        .options(joinedload(Doctor.membership).joinedload(ClinicMembership.user))
        .where(Doctor.id == appt.doctor_id, Doctor.clinic_id == api_key.clinic_id)
    )
    doc_user = doctor.membership.user if doctor and doctor.membership else None
    from app.schemas.appointment import AppointmentResponse

    resp = AppointmentResponse.from_appointment(appt)
    return IntegrationAppointmentResponse(
        id=resp.id,
        clinic_id=resp.clinic_id,
        patient_id=resp.patient_id,
        patient_name=patient.full_name if patient else f"Patient #{resp.patient_id}",
        patient_phone=patient.phone if patient else None,
        doctor_id=resp.doctor_id,
        doctor_name=doc_user.full_name if doc_user else f"Doctor #{resp.doctor_id}",
        doctor_specialization=doctor.specialty if doctor else None,
        starts_at=resp.starts_at,
        ends_at=resp.ends_at,
        service_date=resp.service_date,
        token_number=resp.token_number,
        status=resp.status,
        source=resp.source.value,
        fee_amount=resp.fee_amount,
        payment_status=resp.payment_status,
        payment_mode=resp.payment_mode,
        reason=resp.reason,
    )


@router.post(
    "/appointments/{appointment_id}/cancel",
    response_model=IntegrationAppointmentResponse,
    status_code=status.HTTP_200_OK,
)
def integration_cancel_appointment(
    background_tasks: BackgroundTasks,
    appointment_id: int = Path(..., gt=0),
    api_key: ApiKey = Depends(require_api_key_scopes(ApiKeyScope.APPOINTMENTS_WRITE)),
    db: Session = Depends(get_db),
) -> IntegrationAppointmentResponse:
    """Cancel an appointment scoped to the API key clinic and dispatch cancelled webhook."""
    webhook_jobs: list[dict[str, Any]] = []
    try:
        appt = cancel_appointment(
            db,
            actor_membership=None,
            appointment_id=appointment_id,
            clinic_id_override=api_key.clinic_id,
            webhook_out=webhook_jobs,
        )
    except (
        AppointmentNotFoundError,
        AppointmentPermissionError,
        AppointmentStateError,
        InactiveClinicError,
    ) as exc:
        _raise_integration_api_error(exc)

    for job in webhook_jobs:
        background_tasks.add_task(dispatch_webhook_background, **job)

    return integration_get_appointment(
        appointment_id=appt.id,
        api_key=api_key,
        db=db,
    )
