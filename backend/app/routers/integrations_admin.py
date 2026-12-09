from fastapi import APIRouter, Depends, HTTPException, Path, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.dependencies import require_clinic_roles
from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.schemas.integration import (
    ApiKeyCreateRequest,
    ApiKeyCreateResponse,
    ApiKeyMetadataResponse,
    ClinicIntegrationsOverviewResponse,
    WebhookSettingsResponse,
    WebhookTestResponse,
    WebhookUpdateRequest,
)
from app.services.clinic_membership_service import InactiveClinicError
from app.services.integration_service import (
    IntegrationNotFoundError,
    IntegrationStateError,
    WebhookConfigurationError,
    create_clinic_api_key,
    list_clinic_api_keys,
    revoke_clinic_api_key,
    rotate_clinic_api_key,
    update_clinic_webhook,
)
from app.services.webhook_service import (
    build_appointment_webhook_payload,
    deliver_webhook_now,
)

router = APIRouter(
    prefix="/clinics/{clinic_id}",
    tags=["Clinic Integrations"],
)


def _raise_integration_http_error(exc: Exception) -> None:
    if isinstance(exc, IntegrationNotFoundError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    if isinstance(exc, InactiveClinicError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    if isinstance(exc, IntegrationStateError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    if isinstance(exc, WebhookConfigurationError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    raise exc


@router.get(
    "/integrations",
    response_model=ClinicIntegrationsOverviewResponse,
    status_code=status.HTTP_200_OK,
)
def get_clinic_integrations_endpoint(
    membership: ClinicMembership = Depends(
        require_clinic_roles(ClinicRole.OWNER, ClinicRole.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> ClinicIntegrationsOverviewResponse:
    """Return clinic API key metadata and sanitized webhook configuration (owner/admin)."""
    keys = list_clinic_api_keys(db, clinic_id=membership.clinic_id)
    return ClinicIntegrationsOverviewResponse(
        api_keys=[ApiKeyMetadataResponse.from_api_key(item) for item in keys],
        webhook=WebhookSettingsResponse.from_clinic(membership.clinic),
    )


@router.post(
    "/api-keys",
    response_model=ApiKeyCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_api_key_endpoint(
    payload: ApiKeyCreateRequest,
    membership: ClinicMembership = Depends(
        require_clinic_roles(ClinicRole.OWNER, ClinicRole.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> ApiKeyCreateResponse:
    """Generate a new clinic API key; returns the raw secret once (owner/admin)."""
    try:
        record, raw_key = create_clinic_api_key(
            db,
            actor_membership=membership,
            name=payload.name,
            scopes=payload.scopes,
            expires_at=payload.expires_at,
        )
    except (InactiveClinicError, IntegrationStateError) as exc:
        _raise_integration_http_error(exc)

    return ApiKeyCreateResponse(
        api_key=raw_key,
        key=ApiKeyMetadataResponse.from_api_key(record),
    )


@router.post(
    "/api-keys/{key_id}/rotate",
    response_model=ApiKeyCreateResponse,
    status_code=status.HTTP_200_OK,
)
def rotate_api_key_endpoint(
    key_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(
        require_clinic_roles(ClinicRole.OWNER, ClinicRole.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> ApiKeyCreateResponse:
    """Rotate a clinic API key atomically by creating a replacement and revoking the old key."""
    try:
        record, raw_key = rotate_clinic_api_key(
            db,
            actor_membership=membership,
            key_id=key_id,
        )
    except (
        IntegrationNotFoundError,
        InactiveClinicError,
        IntegrationStateError,
    ) as exc:
        _raise_integration_http_error(exc)

    return ApiKeyCreateResponse(
        api_key=raw_key,
        key=ApiKeyMetadataResponse.from_api_key(record),
    )


@router.delete(
    "/api-keys/{key_id}",
    response_model=ApiKeyMetadataResponse,
    status_code=status.HTTP_200_OK,
)
def revoke_api_key_endpoint(
    key_id: int = Path(..., gt=0),
    membership: ClinicMembership = Depends(
        require_clinic_roles(ClinicRole.OWNER, ClinicRole.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> ApiKeyMetadataResponse:
    """Revoke an active clinic API key (owner/admin)."""
    try:
        record = revoke_clinic_api_key(
            db,
            clinic_id=membership.clinic_id,
            key_id=key_id,
        )
    except (
        IntegrationNotFoundError,
        InactiveClinicError,
        IntegrationStateError,
    ) as exc:
        _raise_integration_http_error(exc)

    return ApiKeyMetadataResponse.from_api_key(record)


@router.put(
    "/webhook",
    response_model=WebhookSettingsResponse,
    status_code=status.HTTP_200_OK,
)
def update_webhook_endpoint(
    payload: WebhookUpdateRequest,
    membership: ClinicMembership = Depends(
        require_clinic_roles(ClinicRole.OWNER, ClinicRole.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> WebhookSettingsResponse:
    """Update outbound webhook URL/enabled flag and optionally rotate signing secret."""
    try:
        clinic, generated_secret = update_clinic_webhook(
            db,
            clinic_id=membership.clinic_id,
            webhook_url=payload.webhook_url,
            webhook_enabled=payload.webhook_enabled,
            rotate_secret=payload.rotate_secret,
        )
    except (InactiveClinicError, WebhookConfigurationError) as exc:
        _raise_integration_http_error(exc)

    return WebhookSettingsResponse.from_clinic(
        clinic,
        generated_secret=generated_secret,
    )


@router.post(
    "/webhook/test",
    response_model=WebhookTestResponse,
    status_code=status.HTTP_200_OK,
)
def test_webhook_endpoint(
    membership: ClinicMembership = Depends(
        require_clinic_roles(ClinicRole.OWNER, ClinicRole.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> WebhookTestResponse:
    """Deliver a signed synthetic webhook test payload immediately and record outcome."""
    clinic = membership.clinic
    if not clinic.webhook_url or not clinic.webhook_secret_encrypted:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Configure a webhook URL and signing secret before testing delivery.",
        )

    payload = build_appointment_webhook_payload(
        event="webhook.test",
        clinic_id=clinic.id,
        clinic_timezone=clinic.timezone,
        appointment_id=0,
        token_number=0,
        service_date=None,
        patient_name="Test Patient",
        patient_phone=None,
        doctor_name="Test Doctor",
        doctor_specialization="General Medicine",
        scheduled_at_iso=clinic.updated_at.isoformat(),
        status="booked",
        source="dashboard",
        fee_amount="0.00",
        payment_status="unpaid",
        payment_mode="none",
    )
    result = deliver_webhook_now(
        clinic_id=clinic.id,
        webhook_url=clinic.webhook_url,
        secret_encrypted=clinic.webhook_secret_encrypted,
        payload=payload,
        db=db,
    )
    return WebhookTestResponse(
        event_id=result.event_id,
        event=result.event,
        ok=result.ok,
        status_code=result.status_code,
        error=result.error,
        attempted_at=result.attempted_at,
    )
