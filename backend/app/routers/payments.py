from fastapi import APIRouter, Depends, Header, HTTPException, Path, Request, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.dependencies import require_clinic_roles
from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.schemas.appointment import AppointmentResponse
from app.schemas.payment import (
    RazorpayOrderCreateRequest,
    RazorpayOrderResponse,
    RazorpayVerifyRequest,
)
from app.services.appointment_service import (
    AppointmentConflictError,
    AppointmentNotFoundError,
    AppointmentPermissionError,
    AppointmentStateError,
)
from app.services.clinic_membership_service import InactiveClinicError
from app.services.payment_service import (
    PaymentGatewayConfigurationError,
    PaymentGatewayUpstreamError,
    PaymentOrderNotFoundError,
    PaymentSignatureError,
    PaymentWebhookPayloadError,
    create_razorpay_order_for_appointment,
    process_razorpay_webhook_event,
    verify_and_capture_razorpay_payment,
)

clinic_payments_router = APIRouter(
    prefix="/clinics/{clinic_id}/appointments",
    tags=["Payments"],
)
webhook_payments_router = APIRouter(
    prefix="/webhooks",
    tags=["Payments"],
)


def _raise_payment_http_error(exc: Exception) -> None:
    if isinstance(exc, (AppointmentNotFoundError, PaymentOrderNotFoundError)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, (InactiveClinicError, AppointmentPermissionError)):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if isinstance(exc, (AppointmentConflictError, AppointmentStateError)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if isinstance(exc, PaymentWebhookPayloadError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    if isinstance(exc, PaymentSignatureError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
    if isinstance(exc, PaymentGatewayConfigurationError):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    if isinstance(exc, PaymentGatewayUpstreamError):
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    raise exc


@clinic_payments_router.post(
    "/{appointment_id}/razorpay/order",
    response_model=RazorpayOrderResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_razorpay_order_endpoint(
    payload: RazorpayOrderCreateRequest | None = None,
    appointment_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(
        require_clinic_roles(
            ClinicRole.OWNER,
            ClinicRole.ADMIN,
            ClinicRole.RECEPTIONIST,
        )
    ),
    db: Session = Depends(get_db),
) -> RazorpayOrderResponse:
    """Create a Razorpay TEST MODE payment order for an unpaid clinic appointment."""
    try:
        order, key_id = create_razorpay_order_for_appointment(
            db,
            actor_membership=membership,
            appointment_id=appointment_id,
            fee_amount_override=payload.fee_amount if payload else None,
        )
    except Exception as exc:
        _raise_payment_http_error(exc)

    return RazorpayOrderResponse(
        id=order.id,
        clinic_id=order.clinic_id,
        appointment_id=order.appointment_id,
        provider=order.provider,
        provider_order_id=order.provider_order_id,
        key_id=key_id,
        amount_paise=order.amount_paise,
        currency=order.currency,
        receipt=order.receipt,
        status=order.status,
        created_at=order.created_at,
    )


@clinic_payments_router.post(
    "/{appointment_id}/razorpay/verify",
    response_model=AppointmentResponse,
    status_code=status.HTTP_200_OK,
)
def verify_razorpay_payment_endpoint(
    payload: RazorpayVerifyRequest,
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
    """Verify Razorpay Checkout payment signature server-side and mark appointment paid."""
    try:
        appointment = verify_and_capture_razorpay_payment(
            db,
            actor_membership=membership,
            appointment_id=appointment_id,
            razorpay_order_id=payload.razorpay_order_id,
            razorpay_payment_id=payload.razorpay_payment_id,
            razorpay_signature=payload.razorpay_signature,
        )
    except Exception as exc:
        _raise_payment_http_error(exc)

    return AppointmentResponse.from_appointment(appointment)


@webhook_payments_router.post(
    "/razorpay",
    status_code=status.HTTP_200_OK,
)
async def razorpay_webhook_endpoint(
    request: Request,
    x_razorpay_signature: str | None = Header(default=None, alias="X-Razorpay-Signature"),
    x_razorpay_event_id: str | None = Header(default=None, alias="X-Razorpay-Event-Id"),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Verify raw webhook HMAC signature, deduplicate events, and sync payment status."""
    raw_body = await request.body()
    try:
        return process_razorpay_webhook_event(
            db,
            raw_body=raw_body,
            signature_header=x_razorpay_signature,
            event_id_header=x_razorpay_event_id,
        )
    except Exception as exc:
        _raise_payment_http_error(exc)
