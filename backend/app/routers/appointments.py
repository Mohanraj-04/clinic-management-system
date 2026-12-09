from collections import OrderedDict
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path, Query, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.dependencies import get_current_clinic_membership, require_clinic_roles
from app.models.appointment import AppointmentStatus, PaymentStatus
from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.schemas.appointment import (
    AppointmentCreateRequest,
    AppointmentListResponse,
    AppointmentResponse,
    AppointmentStatusUpdateRequest,
    AppointmentUpdateRequest,
    CollectPaymentRequest,
    QueueDoctorGroupResponse,
    QueueDoctorSummary,
    QueueItemResponse,
    QueuePatientSummary,
    QueueSummaryMetrics,
    TodayQueueResponse,
    UtcAwareDatetime,
    WalkInAppointmentCreateRequest,
)
from app.services.appointment_service import (
    AppointmentConflictError,
    AppointmentNotFoundError,
    AppointmentPermissionError,
    AppointmentStateError,
    cancel_appointment,
    collect_appointment_payment,
    create_appointment,
    create_walk_in_appointment,
    get_appointment,
    get_today_queue,
    list_appointments,
    update_appointment,
    update_appointment_status,
)
from app.services.clinic_membership_service import InactiveClinicError
from app.services.doctor_service import (
    DoctorNotFoundError,
    InactiveDoctorError,
    InvalidDoctorMembershipError,
)
from app.services.patient_service import (
    InactivePatientError,
    PatientNotFoundError,
    SharedPhoneConflictError,
)
from app.services.webhook_service import dispatch_webhook_background

router = APIRouter(
    prefix="/clinics/{clinic_id}/appointments",
    tags=["Appointments"],
)

_APPOINTMENT_ERROR_STATUS_MAP: dict[type[Exception], int] = {
    AppointmentNotFoundError: status.HTTP_404_NOT_FOUND,
    PatientNotFoundError: status.HTTP_404_NOT_FOUND,
    DoctorNotFoundError: status.HTTP_404_NOT_FOUND,
    AppointmentPermissionError: status.HTTP_403_FORBIDDEN,
    InactiveClinicError: status.HTTP_403_FORBIDDEN,
    AppointmentConflictError: status.HTTP_409_CONFLICT,
    AppointmentStateError: status.HTTP_409_CONFLICT,
    InactivePatientError: status.HTTP_409_CONFLICT,
    InactiveDoctorError: status.HTTP_409_CONFLICT,
    InvalidDoctorMembershipError: status.HTTP_409_CONFLICT,
}


def _raise_appointment_http_error(exc: Exception) -> None:
    if isinstance(exc, SharedPhoneConflictError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": exc.code,
                "message": exc.message,
                "candidates": [
                    {
                        "id": c.id,
                        "full_name": c.full_name,
                        "birth_year": c.birth_year,
                    }
                    for c in exc.candidates
                ],
            },
        ) from exc
    status_code = _APPOINTMENT_ERROR_STATUS_MAP.get(type(exc))
    if status_code is None:
        raise exc
    raise HTTPException(status_code=status_code, detail=str(exc)) from exc


def _enqueue_webhooks(
    background_tasks: BackgroundTasks,
    webhook_jobs: list[dict[str, Any]],
) -> None:
    for job in webhook_jobs:
        background_tasks.add_task(dispatch_webhook_background, **job)


@router.post(
    "",
    response_model=AppointmentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_appointment_endpoint(
    payload: AppointmentCreateRequest,
    background_tasks: BackgroundTasks,
    membership: ClinicMembership = Depends(
        require_clinic_roles(
            ClinicRole.OWNER,
            ClinicRole.ADMIN,
            ClinicRole.RECEPTIONIST,
        )
    ),
    db: Session = Depends(get_db),
) -> AppointmentResponse:
    """Book a clinic appointment (owner, admin, or receptionist)."""
    webhook_jobs: list[dict[str, Any]] = []
    try:
        appointment = create_appointment(
            db,
            actor_membership=membership,
            payload=payload,
            webhook_out=webhook_jobs,
        )
    except (
        PatientNotFoundError,
        DoctorNotFoundError,
        InactiveClinicError,
        InactivePatientError,
        InactiveDoctorError,
        InvalidDoctorMembershipError,
        AppointmentConflictError,
        AppointmentStateError,
        AppointmentPermissionError,
        SharedPhoneConflictError,
    ) as exc:
        _raise_appointment_http_error(exc)

    _enqueue_webhooks(background_tasks, webhook_jobs)
    return AppointmentResponse.from_appointment(appointment)


@router.get(
    "/queue/today",
    response_model=TodayQueueResponse,
    status_code=status.HTTP_200_OK,
)
def get_today_queue_endpoint(
    doctor_id: int | None = Query(default=None, gt=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> TodayQueueResponse:
    """Return today's clinic OPD queue grouped by doctor with token, status, and fee summaries."""
    try:
        clinic, service_date, rows = get_today_queue(
            db,
            clinic_id=membership.clinic_id,
            doctor_id=doctor_id,
        )
    except AppointmentStateError as exc:
        _raise_appointment_http_error(exc)

    counts: dict[str, int] = {s.value: 0 for s in AppointmentStatus}
    unpaid_count = 0
    paid_count = 0
    collected_fee_total = Decimal("0.00")

    groups_map: OrderedDict[int, QueueDoctorGroupResponse] = OrderedDict()
    flat_items: list[QueueItemResponse] = []

    for appt in rows:
        appt_resp = AppointmentResponse.from_appointment(appt)
        counts[appt_resp.status.value] = counts.get(appt_resp.status.value, 0) + 1
        if appt_resp.payment_status == PaymentStatus.PAID:
            paid_count += 1
            collected_fee_total += appt_resp.fee_amount
        elif appt_resp.status not in (
            AppointmentStatus.CANCELLED,
            AppointmentStatus.NO_SHOW,
        ):
            unpaid_count += 1

        include_phone = ClinicRole(membership.role) in (
            ClinicRole.OWNER,
            ClinicRole.ADMIN,
            ClinicRole.RECEPTIONIST,
        )
        patient_summary = QueuePatientSummary(
            id=appt.patient.id if appt.patient else appt.patient_id,
            full_name=appt.patient.full_name if appt.patient else f"Patient #{appt.patient_id}",
            phone=appt.patient.phone if (appt.patient and include_phone) else None,
        )
        doc_user = (
            appt.doctor.membership.user
            if appt.doctor and appt.doctor.membership
            else None
        )
        doctor_summary = QueueDoctorSummary(
            id=appt.doctor.id if appt.doctor else appt.doctor_id,
            full_name=doc_user.full_name if doc_user else f"Doctor #{appt.doctor_id}",
            specialty=appt.doctor.specialty if appt.doctor else None,
        )
        item = QueueItemResponse(
            appointment=appt_resp,
            patient=patient_summary,
            doctor=doctor_summary,
        )
        flat_items.append(item)

        if doctor_summary.id not in groups_map:
            groups_map[doctor_summary.id] = QueueDoctorGroupResponse(
                doctor=doctor_summary,
                items=[],
            )
        groups_map[doctor_summary.id].items.append(item)

    return TodayQueueResponse(
        clinic_id=clinic.id,
        clinic_timezone=clinic.timezone,
        service_date=service_date,
        summary=QueueSummaryMetrics(
            total=len(flat_items),
            booked=counts[AppointmentStatus.BOOKED.value],
            checked_in=counts[AppointmentStatus.CHECKED_IN.value],
            in_consultation=counts[AppointmentStatus.IN_CONSULTATION.value],
            completed=counts[AppointmentStatus.COMPLETED.value],
            cancelled=counts[AppointmentStatus.CANCELLED.value],
            no_show=counts[AppointmentStatus.NO_SHOW.value],
            unpaid_count=unpaid_count,
            paid_count=paid_count,
            collected_fee_total=collected_fee_total,
        ),
        groups=list(groups_map.values()),
        items=flat_items,
    )


@router.post(
    "/walk-in",
    response_model=AppointmentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_walk_in_appointment_endpoint(
    payload: WalkInAppointmentCreateRequest,
    background_tasks: BackgroundTasks,
    membership: ClinicMembership = Depends(
        require_clinic_roles(
            ClinicRole.OWNER,
            ClinicRole.ADMIN,
            ClinicRole.RECEPTIONIST,
        )
    ),
    db: Session = Depends(get_db),
) -> AppointmentResponse:
    """Quick-book a walk-in OPD appointment (resolving/creating patient by phone if needed)."""
    webhook_jobs: list[dict[str, Any]] = []
    try:
        appointment = create_walk_in_appointment(
            db,
            actor_membership=membership,
            payload=payload,
            webhook_out=webhook_jobs,
        )
    except (
        PatientNotFoundError,
        DoctorNotFoundError,
        InactiveClinicError,
        InactivePatientError,
        InactiveDoctorError,
        InvalidDoctorMembershipError,
        AppointmentConflictError,
        AppointmentStateError,
        AppointmentPermissionError,
        SharedPhoneConflictError,
    ) as exc:
        _raise_appointment_http_error(exc)

    _enqueue_webhooks(background_tasks, webhook_jobs)
    return AppointmentResponse.from_appointment(appointment)


@router.get(
    "",
    response_model=AppointmentListResponse,
    status_code=status.HTTP_200_OK,
)
def list_appointments_endpoint(
    appointment_date: date | None = Query(default=None, alias="date"),
    starts_after: UtcAwareDatetime | None = Query(default=None),
    doctor_id: int | None = Query(default=None, gt=0),
    patient_id: int | None = Query(default=None, gt=0),
    appointment_status: AppointmentStatus | None = Query(default=None, alias="status"),
    order: Literal["asc", "desc"] = Query(default="asc"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> AppointmentListResponse:
    """List clinic appointments with optional date, time threshold, doctor, patient, and status filters."""
    try:
        items, total = list_appointments(
            db,
            clinic_id=membership.clinic_id,
            appointment_date=appointment_date,
            starts_after=starts_after,
            doctor_id=doctor_id,
            patient_id=patient_id,
            status=appointment_status,
            order=order,
            limit=limit,
            offset=offset,
        )
    except AppointmentStateError as exc:
        _raise_appointment_http_error(exc)
    return AppointmentListResponse(
        items=[AppointmentResponse.from_appointment(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{appointment_id}",
    response_model=AppointmentResponse,
    status_code=status.HTTP_200_OK,
)
def get_appointment_endpoint(
    appointment_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> AppointmentResponse:
    """Retrieve a single clinic appointment by ID (any active clinic member)."""
    try:
        appointment = get_appointment(
            db,
            clinic_id=membership.clinic_id,
            appointment_id=appointment_id,
        )
    except AppointmentNotFoundError as exc:
        _raise_appointment_http_error(exc)

    return AppointmentResponse.from_appointment(appointment)


@router.patch(
    "/{appointment_id}",
    response_model=AppointmentResponse,
    status_code=status.HTTP_200_OK,
)
def patch_appointment_endpoint(
    payload: AppointmentUpdateRequest,
    appointment_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(
        require_clinic_roles(
            ClinicRole.OWNER,
            ClinicRole.ADMIN,
            ClinicRole.RECEPTIONIST,
        )
    ),
    db: Session = Depends(get_db),
) -> AppointmentResponse:
    """Reschedule or update reason for an active appointment."""
    try:
        appointment = update_appointment(
            db,
            actor_membership=membership,
            appointment_id=appointment_id,
            payload=payload,
        )
    except (
        AppointmentNotFoundError,
        DoctorNotFoundError,
        InactiveClinicError,
        InactivePatientError,
        InactiveDoctorError,
        InvalidDoctorMembershipError,
        AppointmentConflictError,
        AppointmentStateError,
    ) as exc:
        _raise_appointment_http_error(exc)

    return AppointmentResponse.from_appointment(appointment)


@router.post(
    "/{appointment_id}/cancel",
    response_model=AppointmentResponse,
    status_code=status.HTTP_200_OK,
)
def cancel_appointment_endpoint(
    background_tasks: BackgroundTasks,
    appointment_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> AppointmentResponse:
    """Cancel an appointment and release its time slot."""
    webhook_jobs: list[dict[str, Any]] = []
    try:
        appointment = cancel_appointment(
            db,
            actor_membership=membership,
            appointment_id=appointment_id,
            webhook_out=webhook_jobs,
        )
    except (
        AppointmentConflictError,
        AppointmentNotFoundError,
        AppointmentPermissionError,
        InactiveClinicError,
        AppointmentStateError,
    ) as exc:
        _raise_appointment_http_error(exc)

    _enqueue_webhooks(background_tasks, webhook_jobs)
    return AppointmentResponse.from_appointment(appointment)


@router.post(
    "/{appointment_id}/status",
    response_model=AppointmentResponse,
    status_code=status.HTTP_200_OK,
)
def update_appointment_status_endpoint(
    payload: AppointmentStatusUpdateRequest,
    background_tasks: BackgroundTasks,
    appointment_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> AppointmentResponse:
    """Transition an appointment's status."""
    webhook_jobs: list[dict[str, Any]] = []
    try:
        appointment = update_appointment_status(
            db,
            actor_membership=membership,
            appointment_id=appointment_id,
            payload=payload,
            webhook_out=webhook_jobs,
        )
    except (
        AppointmentConflictError,
        AppointmentNotFoundError,
        AppointmentPermissionError,
        InactiveClinicError,
        AppointmentStateError,
    ) as exc:
        _raise_appointment_http_error(exc)

    _enqueue_webhooks(background_tasks, webhook_jobs)
    return AppointmentResponse.from_appointment(appointment)


def _transition_queue_action(
    *,
    target_status: AppointmentStatus,
    background_tasks: BackgroundTasks,
    appointment_id: int,
    membership: ClinicMembership,
    db: Session,
) -> AppointmentResponse:
    webhook_jobs: list[dict[str, Any]] = []
    try:
        appointment = update_appointment_status(
            db,
            actor_membership=membership,
            appointment_id=appointment_id,
            payload=AppointmentStatusUpdateRequest(status=target_status),
            webhook_out=webhook_jobs,
        )
    except (
        AppointmentConflictError,
        AppointmentNotFoundError,
        AppointmentPermissionError,
        InactiveClinicError,
        AppointmentStateError,
    ) as exc:
        _raise_appointment_http_error(exc)

    _enqueue_webhooks(background_tasks, webhook_jobs)
    return AppointmentResponse.from_appointment(appointment)


@router.post(
    "/{appointment_id}/check-in",
    response_model=AppointmentResponse,
    status_code=status.HTTP_200_OK,
)
def check_in_appointment_endpoint(
    background_tasks: BackgroundTasks,
    appointment_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> AppointmentResponse:
    """One-click OPD Check In (`booked -> checked_in`)."""
    return _transition_queue_action(
        target_status=AppointmentStatus.CHECKED_IN,
        background_tasks=background_tasks,
        appointment_id=appointment_id,
        membership=membership,
        db=db,
    )


@router.post(
    "/{appointment_id}/start-consultation",
    response_model=AppointmentResponse,
    status_code=status.HTTP_200_OK,
)
def start_consultation_endpoint(
    background_tasks: BackgroundTasks,
    appointment_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> AppointmentResponse:
    """One-click OPD Start Consultation (`checked_in -> in_consultation`)."""
    return _transition_queue_action(
        target_status=AppointmentStatus.IN_CONSULTATION,
        background_tasks=background_tasks,
        appointment_id=appointment_id,
        membership=membership,
        db=db,
    )


@router.post(
    "/{appointment_id}/complete",
    response_model=AppointmentResponse,
    status_code=status.HTTP_200_OK,
)
def complete_appointment_endpoint(
    background_tasks: BackgroundTasks,
    appointment_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(get_current_clinic_membership),
    db: Session = Depends(get_db),
) -> AppointmentResponse:
    """One-click OPD Complete Consultation (`in_consultation -> completed`)."""
    return _transition_queue_action(
        target_status=AppointmentStatus.COMPLETED,
        background_tasks=background_tasks,
        appointment_id=appointment_id,
        membership=membership,
        db=db,
    )


@router.post(
    "/{appointment_id}/collect-payment",
    response_model=AppointmentResponse,
    status_code=status.HTTP_200_OK,
)
def collect_payment_endpoint(
    payload: CollectPaymentRequest,
    appointment_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(
        require_clinic_roles(
            ClinicRole.OWNER,
            ClinicRole.ADMIN,
            ClinicRole.RECEPTIONIST,
        )
    ),
    db: Session = Depends(get_db),
) -> AppointmentResponse:
    """Record manual consultation fee collection (`upi`, `cash`, or `card`)."""
    try:
        appointment = collect_appointment_payment(
            db,
            actor_membership=membership,
            appointment_id=appointment_id,
            payload=payload,
        )
    except (
        AppointmentConflictError,
        AppointmentNotFoundError,
        AppointmentPermissionError,
        InactiveClinicError,
        AppointmentStateError,
    ) as exc:
        _raise_appointment_http_error(exc)

    return AppointmentResponse.from_appointment(appointment)
