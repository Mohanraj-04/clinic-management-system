"""Backend-focused Razorpay TEST MODE payment integration service.

Creates Razorpay Orders server-side, verifies payment signatures using HMAC-SHA256,
verifies raw webhook signatures, deduplicates webhook event IDs, and synchronizes
appointment payment status atomically under strict lock ordering.
Never enables live mode (`rzp_live_*` blocked) and never stores card details.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import hmac
import json
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.appointment import Appointment, AppointmentStatus, PaymentMode, PaymentStatus
from app.models.clinic import Clinic
from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.models.payment_order import PaymentOrder, PaymentOrderStatus, PaymentWebhookEvent
from app.services.appointment_service import (
    AppointmentConflictError,
    AppointmentNotFoundError,
    AppointmentStateError,
    _ensure_management_for_payment,
    _execute_locked_write,
    _lock_appointment_with_doctors,
)


class PaymentGatewayConfigurationError(Exception):
    """Raised when Razorpay TEST MODE credentials are missing or invalid."""


class PaymentGatewayUpstreamError(Exception):
    """Raised when the Razorpay Orders API fails or returns an unexpected response."""


class PaymentSignatureError(Exception):
    """Raised when Razorpay payment or webhook HMAC-SHA256 verification fails."""


class PaymentOrderNotFoundError(Exception):
    """Raised when a Razorpay payment order does not exist for the appointment."""


class PaymentWebhookPayloadError(Exception):
    """Raised when a signed Razorpay webhook body cannot be decoded as valid JSON."""


def _require_razorpay_test_credentials() -> tuple[str, str]:
    key_id = settings.razorpay_key_id.strip()
    key_secret = settings.razorpay_key_secret.strip()
    if not key_id or not key_secret:
        raise PaymentGatewayConfigurationError(
            "RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET must be configured."
        )
    if key_id.lower().startswith("rzp_live_"):
        raise PaymentGatewayConfigurationError(
            "Only Razorpay TEST MODE keys (rzp_test_*) are allowed."
        )
    if not key_id.startswith("rzp_test_"):
        raise PaymentGatewayConfigurationError(
            "RAZORPAY_KEY_ID must use the 'rzp_test_' prefix for TEST MODE."
        )
    return key_id, key_secret


def sign_razorpay_payment(key_secret: str, order_id: str, payment_id: str) -> str:
    """Compute Razorpay payment HMAC-SHA256 signature over `order_id|payment_id`."""
    message = f"{order_id}|{payment_id}".encode("utf-8")
    return hmac.new(key_secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify_razorpay_payment_signature(
    key_secret: str, order_id: str, payment_id: str, signature: str
) -> bool:
    """Constant-time verification of Razorpay Checkout payment signature."""
    if not key_secret or not order_id or not payment_id or not signature:
        return False
    expected = sign_razorpay_payment(key_secret, order_id, payment_id)
    return hmac.compare_digest(expected, signature.strip())


def sign_razorpay_webhook_body(webhook_secret: str, raw_body: bytes) -> str:
    """Compute Razorpay webhook HMAC-SHA256 hex signature over exact raw request bytes."""
    return hmac.new(webhook_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def verify_razorpay_webhook_signature(
    webhook_secret: str, raw_body: bytes, signature_header: str
) -> bool:
    """Constant-time verification of `X-Razorpay-Signature` against raw HTTP body bytes."""
    if not webhook_secret or not signature_header:
        return False
    expected = sign_razorpay_webhook_body(webhook_secret, raw_body)
    return hmac.compare_digest(expected, signature_header.strip())


def create_razorpay_order_for_appointment(
    db: Session,
    *,
    actor_membership: ClinicMembership,
    appointment_id: int,
    fee_amount_override: Decimal | None = None,
    transport: httpx.BaseTransport | None = None,
) -> tuple[PaymentOrder, str]:
    """Create a Razorpay TEST MODE order for an unpaid active clinic appointment."""
    _ensure_management_for_payment(ClinicRole(actor_membership.role))
    key_id, key_secret = _require_razorpay_test_credentials()
    clinic_id = actor_membership.clinic_id
    actor_user_id = actor_membership.user_id

    def _prepare_and_check_existing() -> tuple[Decimal, int, str, PaymentOrder | None]:
        clinic = db.get(Clinic, clinic_id)
        if clinic is None or not clinic.is_active:
            raise AppointmentStateError("Active clinic not found.")
        appointment = db.scalar(
            select(Appointment).where(
                Appointment.id == appointment_id,
                Appointment.clinic_id == clinic_id,
            )
        )
        if appointment is None:
            raise AppointmentNotFoundError()
        if AppointmentStatus(appointment.status) in (
            AppointmentStatus.CANCELLED,
            AppointmentStatus.NO_SHOW,
        ):
            raise AppointmentStateError(
                "Cannot create a payment order for a cancelled or no-show appointment."
            )
        if PaymentStatus(appointment.payment_status) == PaymentStatus.PAID:
            raise AppointmentConflictError("Appointment fee has already been paid.")

        fee = (
            fee_amount_override
            if fee_amount_override is not None
            else Decimal(appointment.fee_amount)
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if fee < Decimal("1.00"):
            raise AppointmentStateError(
                "Razorpay payment orders require an amount of at least 1.00 INR."
            )

        amount_paise = int((fee * 100).to_integral_value(rounding=ROUND_HALF_UP))
        receipt = f"vx_c{clinic_id}_a{appointment_id}"[:40]
        existing_open = db.scalar(
            select(PaymentOrder)
            .where(
                PaymentOrder.clinic_id == clinic_id,
                PaymentOrder.appointment_id == appointment.id,
                PaymentOrder.status == PaymentOrderStatus.CREATED.value,
                PaymentOrder.amount_paise == amount_paise,
                PaymentOrder.currency == "INR",
            )
            .order_by(PaymentOrder.id.desc())
        )
        return fee, amount_paise, receipt, existing_open

    try:
        fee, amount_paise, receipt, existing_open = _prepare_and_check_existing()
        if existing_open is not None:
            db.refresh(existing_open)
            db.expunge(existing_open)
            return existing_open, key_id
    finally:
        # Never keep a DB transaction or row lock open across external Razorpay HTTP I/O.
        db.rollback()

    client_kwargs: dict[str, Any] = {"timeout": 10.0}
    if transport is not None:
        client_kwargs["transport"] = transport

    url = f"{settings.razorpay_api_base_url.rstrip('/')}/orders"
    try:
        with httpx.Client(**client_kwargs) as client:
            response = client.post(
                url,
                auth=(key_id, key_secret),
                json={
                    "amount": amount_paise,
                    "currency": "INR",
                    "receipt": receipt,
                    "notes": {
                        "clinic_id": str(clinic_id),
                        "appointment_id": str(appointment_id),
                    },
                },
            )
    except httpx.HTTPError as exc:
        raise PaymentGatewayUpstreamError(
            f"Razorpay Orders API request failed ({type(exc).__name__})."
        ) from exc

    if response.status_code < 200 or response.status_code >= 300:
        raise PaymentGatewayUpstreamError(
            f"Razorpay Orders API returned HTTP {response.status_code}."
        )

    data = response.json()
    order_id = str(data.get("id") or "").strip()
    if not order_id:
        raise PaymentGatewayUpstreamError("Razorpay Orders API response omitted order id.")

    def _persist() -> PaymentOrder:
        appointment, _, _, _ = _lock_appointment_with_doctors(
            db,
            clinic_id=clinic_id,
            appointment_id=appointment_id,
            require_usable_target=False,
        )
        if AppointmentStatus(appointment.status) in (
            AppointmentStatus.CANCELLED,
            AppointmentStatus.NO_SHOW,
        ):
            raise AppointmentStateError(
                "Cannot create a payment order for a cancelled or no-show appointment."
            )
        if PaymentStatus(appointment.payment_status) == PaymentStatus.PAID:
            raise AppointmentConflictError("Appointment fee has already been paid.")

        existing_under_lock = db.scalar(
            select(PaymentOrder)
            .where(
                PaymentOrder.clinic_id == clinic_id,
                PaymentOrder.appointment_id == appointment.id,
                PaymentOrder.status == PaymentOrderStatus.CREATED.value,
                PaymentOrder.amount_paise == amount_paise,
                PaymentOrder.currency == "INR",
            )
            .order_by(PaymentOrder.id.desc())
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if existing_under_lock is not None:
            return existing_under_lock

        if fee_amount_override is not None:
            appointment.fee_amount = fee

        order = PaymentOrder(
            clinic_id=clinic_id,
            appointment_id=appointment.id,
            provider="razorpay",
            provider_order_id=order_id,
            amount_paise=amount_paise,
            currency="INR",
            receipt=receipt,
            status=PaymentOrderStatus.CREATED.value,
            created_by_user_id=actor_user_id,
        )
        db.add(order)
        db.commit()
        db.refresh(order)
        return order

    order = _execute_locked_write(db, _persist)
    return order, key_id


def verify_and_capture_razorpay_payment(
    db: Session,
    *,
    actor_membership: ClinicMembership,
    appointment_id: int,
    razorpay_order_id: str,
    razorpay_payment_id: str,
    razorpay_signature: str,
) -> Appointment:
    """Verify Checkout HMAC signature server-side and mark appointment fee paid."""
    _ensure_management_for_payment(ClinicRole(actor_membership.role))
    _, key_secret = _require_razorpay_test_credentials()
    clinic_id = actor_membership.clinic_id
    actor_user_id = actor_membership.user_id

    if not verify_razorpay_payment_signature(
        key_secret,
        razorpay_order_id,
        razorpay_payment_id,
        razorpay_signature,
    ):
        raise PaymentSignatureError("Invalid Razorpay payment signature.")

    def _run() -> Appointment:
        appointment, _, _, _ = _lock_appointment_with_doctors(
            db,
            clinic_id=clinic_id,
            appointment_id=appointment_id,
            require_usable_target=False,
        )
        order = db.scalar(
            select(PaymentOrder)
            .where(
                PaymentOrder.clinic_id == clinic_id,
                PaymentOrder.appointment_id == appointment.id,
                PaymentOrder.provider_order_id == razorpay_order_id,
            )
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if order is None:
            raise PaymentOrderNotFoundError("Payment order not found for this appointment.")

        if (
            order.status == PaymentOrderStatus.PAID.value
            and order.provider_payment_id == razorpay_payment_id
        ):
            return appointment
        if order.status == PaymentOrderStatus.PAID.value:
            raise AppointmentConflictError("Payment order has already been paid.")
        if PaymentStatus(appointment.payment_status) == PaymentStatus.PAID:
            raise AppointmentConflictError("Appointment fee has already been paid.")

        if AppointmentStatus(appointment.status) in (
            AppointmentStatus.CANCELLED,
            AppointmentStatus.NO_SHOW,
        ):
            raise AppointmentStateError(
                "Cannot mark payment captured on a cancelled or no-show appointment."
            )

        now_utc = datetime.now(timezone.utc)
        order.provider_payment_id = razorpay_payment_id
        order.status = PaymentOrderStatus.PAID.value
        order.verified_at = now_utc
        order.failure_reason = None

        appointment.fee_amount = (
            Decimal(order.amount_paise) / Decimal("100")
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        appointment.payment_status = PaymentStatus.PAID.value
        appointment.payment_mode = PaymentMode.RAZORPAY.value
        appointment.payment_collected_at = now_utc
        appointment.payment_collected_by_user_id = actor_user_id

        db.commit()
        db.refresh(appointment)
        return appointment

    return _execute_locked_write(db, _run)


def process_razorpay_webhook_event(
    db: Session,
    *,
    raw_body: bytes,
    signature_header: str | None,
    event_id_header: str | None,
) -> dict[str, Any]:
    """Verify raw webhook HMAC signature, deduplicate by event_id, and sync payment state."""
    webhook_secret = settings.razorpay_webhook_secret.strip()
    if not webhook_secret:
        raise PaymentGatewayConfigurationError(
            "RAZORPAY_WEBHOOK_SECRET must be configured."
        )
    if not verify_razorpay_webhook_signature(
        webhook_secret, raw_body, signature_header or ""
    ):
        raise PaymentSignatureError("Invalid Razorpay webhook signature.")

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PaymentWebhookPayloadError("Malformed Razorpay webhook JSON payload.") from exc
    if not isinstance(payload, dict):
        raise PaymentWebhookPayloadError("Razorpay webhook payload must be a JSON object.")
    payload_sha256 = hashlib.sha256(raw_body).hexdigest()
    event_type = str(payload.get("event") or "unknown")
    event_id = (event_id_header or "").strip() or f"sha256_{payload_sha256}"

    payment_entity = (
        payload.get("payload", {}).get("payment", {}).get("entity", {}) or {}
    )
    order_entity = payload.get("payload", {}).get("order", {}).get("entity", {}) or {}
    provider_payment_id = payment_entity.get("id")
    provider_order_id = payment_entity.get("order_id") or order_entity.get("id")

    def _run() -> dict[str, Any]:
        existing_evt = db.scalar(
            select(PaymentWebhookEvent).where(
                PaymentWebhookEvent.event_id == event_id
            )
        )
        if existing_evt is not None:
            return {"status": "duplicate_ignored", "event_id": event_id}

        # Non-locking discovery so we acquire Appointment -> PaymentOrder in global order.
        discovered = (
            db.execute(
                select(
                    PaymentOrder.id,
                    PaymentOrder.clinic_id,
                    PaymentOrder.appointment_id,
                ).where(PaymentOrder.provider_order_id == provider_order_id)
            ).first()
            if provider_order_id
            else None
        )

        appointment: Appointment | None = None
        order: PaymentOrder | None = None
        if discovered is not None:
            discovered_order_id, discovered_clinic_id, discovered_appt_id = discovered
            appointment = db.scalar(
                select(Appointment)
                .where(
                    Appointment.id == discovered_appt_id,
                    Appointment.clinic_id == discovered_clinic_id,
                )
                .execution_options(populate_existing=True)
                .with_for_update()
            )
            order = db.scalar(
                select(PaymentOrder)
                .where(PaymentOrder.id == discovered_order_id)
                .execution_options(populate_existing=True)
                .with_for_update()
            )

        try:
            with db.begin_nested():
                db.add(
                    PaymentWebhookEvent(
                        clinic_id=order.clinic_id if order else None,
                        provider="razorpay",
                        event_id=event_id,
                        event_type=event_type,
                        provider_order_id=provider_order_id,
                        provider_payment_id=provider_payment_id,
                        payload_sha256=payload_sha256,
                    )
                )
                db.flush()
        except IntegrityError:
            db.rollback()
            return {"status": "duplicate_ignored", "event_id": event_id}

        already_paid_conflict = False
        if order is not None and event_type in ("payment.captured", "order.paid"):
            same_paid_order = order.status == PaymentOrderStatus.PAID.value and (
                not provider_payment_id or order.provider_payment_id == provider_payment_id
            )
            appt_already_paid_elsewhere = (
                appointment is not None
                and PaymentStatus(appointment.payment_status) == PaymentStatus.PAID
                and not same_paid_order
            )
            if appt_already_paid_elsewhere:
                already_paid_conflict = True
            else:
                now_utc = datetime.now(timezone.utc)
                order.status = PaymentOrderStatus.PAID.value
                if provider_payment_id:
                    order.provider_payment_id = provider_payment_id
                order.verified_at = now_utc
                order.failure_reason = None
                if (
                    appointment is not None
                    and appointment.status
                    not in (AppointmentStatus.CANCELLED.value, AppointmentStatus.NO_SHOW.value)
                ):
                    appointment.fee_amount = (
                        Decimal(order.amount_paise) / Decimal("100")
                    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    appointment.payment_status = PaymentStatus.PAID.value
                    appointment.payment_mode = PaymentMode.RAZORPAY.value
                    appointment.payment_collected_at = now_utc
        elif order is not None and event_type == "payment.failed":
            if order.status != PaymentOrderStatus.PAID.value:
                order.status = PaymentOrderStatus.FAILED.value
                reason = (
                    payment_entity.get("error_description")
                    or payment_entity.get("error_reason")
                    or "Payment failed"
                )
                order.failure_reason = str(reason)[:255]

        db.commit()
        if already_paid_conflict:
            return {
                "status": "already_paid_ignored",
                "event_id": event_id,
                "event": event_type,
            }
        return {"status": "processed", "event_id": event_id, "event": event_type}

    return _execute_locked_write(db, _run)
