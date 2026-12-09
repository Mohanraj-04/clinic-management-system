from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import time
from typing import Any
import uuid

import httpx
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.clinic import Clinic
from app.services.integration_service import (
    WebhookConfigurationError,
    decrypt_webhook_secret,
    validate_webhook_url,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WebhookDeliveryResult:
    """Sanitized outcome of an outbound webhook delivery attempt."""

    event_id: str
    event: str
    ok: bool
    status_code: int | None
    error: str | None
    attempted_at: datetime


def sign_webhook_payload(secret: str, timestamp: str, raw_body: bytes) -> str:
    """Compute HMAC-SHA256 signature header (`sha256=<hex>`) over `timestamp + '.' + raw_body`."""
    message = f"{timestamp}.".encode("utf-8") + raw_body
    digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook_signature(
    secret: str,
    timestamp: str,
    raw_body: bytes,
    signature_header: str,
    *,
    now_ts: int | None = None,
    max_age_seconds: int = 300,
) -> bool:
    """Constant-time verification of Valoxis HMAC webhook signature with replay window check."""
    if not secret or not timestamp or not signature_header:
        return False
    try:
        parsed_ts = int(timestamp)
    except ValueError:
        return False

    current_ts = int(time.time()) if now_ts is None else now_ts
    if abs(current_ts - parsed_ts) > max_age_seconds:
        return False

    expected = sign_webhook_payload(secret, timestamp, raw_body)
    return hmac.compare_digest(expected, signature_header)


def build_appointment_webhook_payload(
    *,
    event: str,
    clinic_id: int,
    clinic_timezone: str,
    appointment_id: int,
    token_number: int | None,
    service_date: str | None,
    patient_name: str,
    patient_phone: str | None,
    doctor_name: str,
    doctor_specialization: str | None,
    scheduled_at_iso: str,
    status: str,
    source: str,
    fee_amount: str,
    payment_status: str,
    payment_mode: str,
    previous_status: str | None = None,
    new_status: str | None = None,
) -> dict[str, Any]:
    """Construct the canonical Valoxis outbound webhook payload."""
    payload: dict[str, Any] = {
        "event": event,
        "event_id": f"evt_{uuid.uuid4().hex}",
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "clinic_id": clinic_id,
        "clinic_timezone": clinic_timezone,
        "appointment_id": appointment_id,
        "token_number": token_number,
        "service_date": service_date,
        "patient": {
            "name": patient_name,
            "phone": patient_phone,
        },
        "doctor": {
            "name": doctor_name,
            "specialization": doctor_specialization,
        },
        "scheduled_at": scheduled_at_iso,
        "status": status,
        "source": source,
        "fee_amount": fee_amount,
        "payment_status": payment_status,
        "payment_mode": payment_mode,
    }
    if previous_status is not None or new_status is not None:
        payload["changes"] = {
            "previous_status": previous_status,
            "new_status": new_status,
        }
    return payload


def _persist_delivery_status(
    db: Session,
    *,
    clinic_id: int,
    result: WebhookDeliveryResult,
) -> None:
    clinic = db.get(Clinic, clinic_id)
    if clinic is None:
        return
    clinic.webhook_last_status_code = result.status_code
    clinic.webhook_last_error = (
        result.error[:500] if result.error else None
    )
    clinic.webhook_last_attempted_at = result.attempted_at
    if result.ok:
        clinic.webhook_last_succeeded_at = result.attempted_at
    db.commit()


def deliver_webhook_now(
    *,
    clinic_id: int,
    webhook_url: str,
    secret_encrypted: str,
    payload: dict[str, Any],
    transport: httpx.BaseTransport | None = None,
    db: Session | None = None,
) -> WebhookDeliveryResult:
    """Sign exact JSON bytes and deliver outbound webhook with bounded timeout, retries, and SSRF validation."""
    event = str(payload.get("event") or "unknown")
    event_id = str(payload.get("event_id") or f"evt_{uuid.uuid4().hex}")
    attempted_at = datetime.now(timezone.utc)

    try:
        validated_url = validate_webhook_url(webhook_url, resolve_dns=transport is None)
        secret = decrypt_webhook_secret(secret_encrypted)
    except WebhookConfigurationError as exc:
        result = WebhookDeliveryResult(
            event_id=event_id,
            event=event,
            ok=False,
            status_code=None,
            error=str(exc),
            attempted_at=attempted_at,
        )
        if db is not None:
            _persist_delivery_status(db, clinic_id=clinic_id, result=result)
        return result

    raw_body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    timestamp = str(int(time.time()))
    signature = sign_webhook_payload(secret, timestamp, raw_body)
    headers = {
        "Content-Type": "application/json",
        "X-Valoxis-Timestamp": timestamp,
        "X-Valoxis-Signature": signature,
        "X-Valoxis-Event": event,
        "X-Valoxis-Event-Id": event_id,
    }

    last_status: int | None = None
    last_error: str | None = None
    succeeded = False
    max_attempts = max(1, settings.webhook_max_attempts)

    client_kwargs: dict[str, Any] = {
        "timeout": settings.webhook_timeout_seconds,
        "follow_redirects": False,
    }
    if transport is not None:
        client_kwargs["transport"] = transport

    with httpx.Client(**client_kwargs) as client:
        for attempt in range(1, max_attempts + 1):
            try:
                response = client.post(
                    validated_url,
                    content=raw_body,
                    headers=headers,
                )
                last_status = response.status_code
                if 200 <= response.status_code < 300:
                    succeeded = True
                    last_error = None
                    break
                if 300 <= response.status_code < 400:
                    last_error = f"Webhook endpoint returned disallowed redirect HTTP {response.status_code}."
                    break
                last_error = f"HTTP {response.status_code} response from webhook target."
                if response.status_code < 500:
                    break
            except httpx.TimeoutException:
                last_error = "Webhook request timed out."
            except httpx.HTTPError as exc:
                last_error = f"Webhook network error ({type(exc).__name__})."

            if attempt < max_attempts:
                time.sleep(0.2)

    result = WebhookDeliveryResult(
        event_id=event_id,
        event=event,
        ok=succeeded,
        status_code=last_status,
        error=last_error,
        attempted_at=attempted_at,
    )

    logger.info(
        "Webhook delivery clinic_id=%s event=%s event_id=%s ok=%s status=%s",
        clinic_id,
        event,
        event_id,
        succeeded,
        last_status,
    )

    if db is not None:
        _persist_delivery_status(db, clinic_id=clinic_id, result=result)
    else:
        with SessionLocal() as status_db:
            _persist_delivery_status(status_db, clinic_id=clinic_id, result=result)

    return result


def dispatch_webhook_background(
    *,
    clinic_id: int,
    webhook_url: str,
    secret_encrypted: str,
    payload: dict[str, Any],
) -> None:
    """BackgroundTasks entrypoint delivering outbound webhooks safely post-commit."""
    try:
        deliver_webhook_now(
            clinic_id=clinic_id,
            webhook_url=webhook_url,
            secret_encrypted=secret_encrypted,
            payload=payload,
            db=None,
        )
    except Exception as exc:
        logger.warning(
            "Unhandled webhook dispatch exception for clinic_id=%s: %s",
            clinic_id,
            type(exc).__name__,
        )
