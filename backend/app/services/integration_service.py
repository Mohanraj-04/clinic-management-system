import base64
from datetime import datetime, timezone
import hashlib
import hmac
import ipaddress
import re
import secrets
import socket
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.api_key import ApiKey, ApiKeyScope, DEFAULT_INTEGRATION_SCOPES
from app.models.clinic import Clinic
from app.models.clinic_membership import ClinicMembership
from app.services.clinic_membership_service import (
    InactiveClinicError,
    lock_active_clinic_shared,
)

API_KEY_PREFIX_TAG = "vx_live_"
_MIN_SCOPES = frozenset(scope.value for scope in ApiKeyScope)
_BLOCKED_HOSTNAMES = frozenset({"localhost", "localhost.localdomain"})


class IntegrationNotFoundError(Exception):
    """Raised when an API key or integration target cannot be found."""


class IntegrationStateError(Exception):
    """Raised when an integration operation conflicts with current key/clinic state."""


class WebhookConfigurationError(Exception):
    """Raised when webhook URL validation or encryption configuration fails."""


class InvalidApiKeyError(Exception):
    """Raised when an incoming X-Clinic-API-Key is missing, malformed, revoked, or expired."""


def normalize_phone_digits(phone: str) -> str:
    """Return digits-only form of a phone number for clinic-scoped matching."""
    return re.sub(r"\D", "", phone or "")


def hash_api_key(raw_key: str) -> str:
    """Compute SHA-256 hex digest of an API key."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def normalize_scopes(scopes: list[ApiKeyScope | str] | None) -> str:
    """Validate and serialize API key scopes deterministically."""
    if not scopes:
        return ",".join(sorted(DEFAULT_INTEGRATION_SCOPES))
    normalized: list[str] = []
    for raw_scope in scopes:
        value = raw_scope.value if isinstance(raw_scope, ApiKeyScope) else str(raw_scope).strip()
        if value not in _MIN_SCOPES:
            raise ValueError(f"Unsupported API key scope: {value!r}")
        if value not in normalized:
            normalized.append(value)
    return ",".join(sorted(normalized))


def _derive_fernet_key() -> bytes:
    configured = settings.integration_encryption_key.strip()
    if not configured:
        if settings.is_production:
            raise WebhookConfigurationError(
                "INTEGRATION_ENCRYPTION_KEY must be configured in production to store webhook secrets."
            )
        seed = f"valoxis-dev-webhook:{settings.jwt_secret_key}".encode("utf-8")
        return base64.urlsafe_b64encode(hashlib.sha256(seed).digest())
    if settings.is_production:
        lowered = configured.lower()
        if len(configured.encode("utf-8")) < 32 or any(
            marker in lowered
            for marker in ("replace-with", "changeme", "generate-", "placeholder", "example")
        ):
            raise WebhookConfigurationError(
                "INTEGRATION_ENCRYPTION_KEY must be a non-placeholder secret of at least 32 bytes in production."
            )

    digest = hashlib.sha256(configured.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


def encrypt_webhook_secret(plaintext_secret: str) -> str:
    """Encrypt a clinic webhook signing secret before DB persistence."""
    fernet = Fernet(_derive_fernet_key())
    return fernet.encrypt(plaintext_secret.encode("utf-8")).decode("ascii")


def decrypt_webhook_secret(ciphertext: str) -> str:
    """Decrypt a stored clinic webhook signing secret for HMAC signing."""
    fernet = Fernet(_derive_fernet_key())
    try:
        return fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise WebhookConfigurationError(
            "Stored webhook secret could not be decrypted with the active encryption key."
        ) from exc


def generate_webhook_secret() -> str:
    """Generate a high-entropy webhook signing secret."""
    return f"whsec_{secrets.token_urlsafe(32)}"


def _is_disallowed_ip(ip_str: str) -> bool:
    try:
        ip_obj = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    if not ip_obj.is_global:
        return True
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    ):
        return True
    return False


def validate_webhook_url(raw_url: str, *, resolve_dns: bool = False) -> str:
    """Validate an outbound webhook URL against SSRF, scheme rules, and non-global IPs."""
    url = (raw_url or "").strip()
    if not url:
        raise WebhookConfigurationError("Webhook URL is required when enabling webhooks.")
    if len(url) > 500:
        raise WebhookConfigurationError("Webhook URL must be 500 characters or fewer.")

    parsed = urlparse(url)
    scheme = (parsed.scheme or "").lower()
    if settings.is_production or not settings.webhook_allow_http_in_dev:
        if scheme != "https":
            raise WebhookConfigurationError("Webhook URL must use HTTPS.")
    elif scheme not in ("https", "http"):
        raise WebhookConfigurationError("Webhook URL must use HTTPS (or HTTP in development).")

    if parsed.username or parsed.password:
        raise WebhookConfigurationError("Webhook URL must not contain embedded credentials.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise WebhookConfigurationError("Webhook URL must specify a valid hostname.")
    if hostname in _BLOCKED_HOSTNAMES or hostname.endswith(".localhost") or hostname.endswith(".local"):
        raise WebhookConfigurationError("Webhook URL cannot target localhost or local network hostnames.")

    # Direct IP literal check
    try:
        ipaddress.ip_address(hostname)
        if _is_disallowed_ip(hostname):
            raise WebhookConfigurationError(
                "Webhook URL cannot target private, loopback, link-local, or reserved IP addresses."
            )
    except ValueError:
        pass

    if resolve_dns:
        port = parsed.port or (443 if scheme == "https" else 80)
        try:
            addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise WebhookConfigurationError(
                "Webhook destination hostname could not be resolved safely."
            ) from exc
        if not addr_infos:
            raise WebhookConfigurationError("Webhook destination resolved no network addresses.")
        for info in addr_infos:
            ip_candidate = info[4][0]
            if _is_disallowed_ip(ip_candidate):
                raise WebhookConfigurationError(
                    "Webhook destination resolves to a blocked private, loopback, or metadata IP address."
                )

    return url


def list_clinic_api_keys(db: Session, *, clinic_id: int) -> list[ApiKey]:
    """List API keys belonging to the specified clinic ordered newest first."""
    stmt = (
        select(ApiKey)
        .where(ApiKey.clinic_id == clinic_id)
        .order_by(ApiKey.id.desc())
    )
    return list(db.scalars(stmt).all())


def create_clinic_api_key(
    db: Session,
    *,
    actor_membership: ClinicMembership,
    name: str,
    scopes: list[ApiKeyScope | str] | None = None,
    expires_at: datetime | None = None,
    revoke_key_id: int | None = None,
) -> tuple[ApiKey, str]:
    """Create a cryptographically random clinic API key and store only its SHA-256 hash."""
    clinic_id = actor_membership.clinic_id
    actor_user_id = actor_membership.user_id
    clean_name = name.strip()
    if not clean_name:
        raise IntegrationStateError("API key name cannot be blank.")

    normalized_scopes = normalize_scopes(scopes)
    now_utc = datetime.now(timezone.utc)
    if expires_at is not None:
        exp_utc = (
            expires_at.replace(tzinfo=timezone.utc)
            if expires_at.tzinfo is None
            else expires_at.astimezone(timezone.utc)
        )
        if exp_utc <= now_utc:
            raise IntegrationStateError("API key expiration must be in the future.")
    else:
        exp_utc = None

    raw_key = f"{API_KEY_PREFIX_TAG}{secrets.token_urlsafe(32)}"
    key_prefix = raw_key[:16]
    digest = hash_api_key(raw_key)

    try:
        lock_active_clinic_shared(db, clinic_id=clinic_id)
        if revoke_key_id is not None:
            old_key = db.scalar(
                select(ApiKey)
                .where(ApiKey.id == revoke_key_id, ApiKey.clinic_id == clinic_id)
                .execution_options(populate_existing=True)
                .with_for_update()
            )
            if old_key is None:
                raise IntegrationNotFoundError("API key not found.")
            if old_key.is_active:
                old_key.is_active = False
                old_key.revoked_at = now_utc

        record = ApiKey(
            clinic_id=clinic_id,
            name=clean_name,
            key_prefix=key_prefix,
            key_hash=digest,
            scopes=normalized_scopes,
            is_active=True,
            expires_at=exp_utc,
            created_by_user_id=actor_user_id,
        )
        db.add(record)
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(record)
    return record, raw_key


def revoke_clinic_api_key(
    db: Session,
    *,
    clinic_id: int,
    key_id: int,
) -> ApiKey:
    """Revoke an active clinic API key."""
    try:
        lock_active_clinic_shared(db, clinic_id=clinic_id)
        record = db.scalar(
            select(ApiKey)
            .where(ApiKey.id == key_id, ApiKey.clinic_id == clinic_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if record is None:
            raise IntegrationNotFoundError("API key not found.")
        if not record.is_active:
            raise IntegrationStateError("API key is already revoked.")

        record.is_active = False
        record.revoked_at = datetime.now(timezone.utc)
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(record)
    return record


def rotate_clinic_api_key(
    db: Session,
    *,
    actor_membership: ClinicMembership,
    key_id: int,
) -> tuple[ApiKey, str]:
    """Rotate a clinic API key by revoking the old record and creating a replacement."""
    existing = db.scalar(
        select(ApiKey).where(
            ApiKey.id == key_id,
            ApiKey.clinic_id == actor_membership.clinic_id,
        )
    )
    if existing is None:
        raise IntegrationNotFoundError("API key not found.")
    if not existing.is_active:
        raise IntegrationStateError("Cannot rotate a revoked API key.")

    scopes_list = [s for s in existing.scopes.split(",") if s]
    expires = existing.expires_at
    now_utc = datetime.now(timezone.utc)
    if expires is not None:
        exp_utc = (
            expires.replace(tzinfo=timezone.utc)
            if expires.tzinfo is None
            else expires.astimezone(timezone.utc)
        )
        if exp_utc <= now_utc:
            expires = None

    return create_clinic_api_key(
        db,
        actor_membership=actor_membership,
        name=existing.name,
        scopes=scopes_list,
        expires_at=expires,
        revoke_key_id=existing.id,
    )


def authenticate_clinic_api_key(db: Session, raw_key: str | None) -> ApiKey:
    """Validate an incoming X-Clinic-API-Key header and return the ApiKey with active Clinic."""
    if not raw_key or not raw_key.startswith(API_KEY_PREFIX_TAG):
        raise InvalidApiKeyError("Invalid or missing clinic API key.")

    candidate_hash = hash_api_key(raw_key.strip())
    record = db.scalar(select(ApiKey).where(ApiKey.key_hash == candidate_hash))
    if record is None or not hmac.compare_digest(record.key_hash, candidate_hash):
        raise InvalidApiKeyError("Invalid or missing clinic API key.")

    if not record.is_active or record.revoked_at is not None:
        raise InvalidApiKeyError("Clinic API key has been revoked.")

    now_utc = datetime.now(timezone.utc)
    if record.expires_at is not None:
        exp_utc = (
            record.expires_at.replace(tzinfo=timezone.utc)
            if record.expires_at.tzinfo is None
            else record.expires_at.astimezone(timezone.utc)
        )
        if exp_utc <= now_utc:
            raise InvalidApiKeyError("Clinic API key has expired.")

    clinic = db.get(Clinic, record.clinic_id)
    if clinic is None or not clinic.is_active:
        raise InactiveClinicError()

    db.execute(
        update(ApiKey).where(ApiKey.id == record.id).values(last_used_at=now_utc)
    )
    db.commit()
    db.refresh(record)
    _ = record.clinic
    return record


def update_clinic_webhook(
    db: Session,
    *,
    clinic_id: int,
    webhook_url: str | None,
    webhook_enabled: bool,
    rotate_secret: bool = False,
) -> tuple[Clinic, str | None]:
    """Update clinic outbound webhook settings cleanly with SSRF checks and encrypted secret storage."""
    clean_url = (webhook_url or "").strip() or None
    if webhook_enabled or clean_url is not None:
        clean_url = validate_webhook_url(clean_url or "", resolve_dns=False)

    new_plaintext_secret: str | None = None
    try:
        clinic = lock_active_clinic_shared(db, clinic_id=clinic_id)
        if rotate_secret or (clean_url is not None and not clinic.webhook_secret_encrypted):
            new_plaintext_secret = generate_webhook_secret()
            clinic.webhook_secret_encrypted = encrypt_webhook_secret(new_plaintext_secret)

        clinic.webhook_url = clean_url
        clinic.webhook_enabled = bool(webhook_enabled and clean_url is not None)
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(clinic)
    return clinic, new_plaintext_secret
