from datetime import datetime, timedelta, timezone

import jwt
from pwdlib import PasswordHash
from pwdlib.exceptions import HashVerificationError, UnknownHashError
from pwdlib.hashers.argon2 import Argon2Hasher

from app.core.config import settings

JWT_ALGORITHM = "HS256"
MIN_JWT_SECRET_BYTES = 32

password_hash = PasswordHash((Argon2Hasher(),))


class InvalidTokenError(Exception):
    """Raised when a bearer access token is invalid, malformed, or expired."""


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2 without modifying the input string."""
    if not password:
        raise ValueError("Password must not be empty.")
    return password_hash.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against an Argon2 hash."""
    if not plain_password or not hashed_password:
        return False
    try:
        return password_hash.verify(plain_password, hashed_password)
    except (UnknownHashError, HashVerificationError):
        return False


def _get_validated_jwt_secret() -> str:
    secret = settings.jwt_secret_key
    if not secret or len(secret.encode("utf-8")) < MIN_JWT_SECRET_BYTES:
        raise RuntimeError(
            "JWT_SECRET_KEY must be configured with at least 32 bytes."
        )
    return secret


def create_access_token(
    subject: str | int,
    expires_delta: timedelta | None = None,
) -> str:
    """Create a signed HS256 JWT access token for the given subject."""
    secret = _get_validated_jwt_secret()
    now = datetime.now(timezone.utc)
    delta = (
        expires_delta
        if expires_delta is not None
        else timedelta(minutes=settings.jwt_access_token_expire_minutes)
    )
    if delta.total_seconds() <= 0:
        raise ValueError("Token expiration delta must be positive.")

    payload = {
        "sub": str(subject),
        "type": "access",
        "iat": now,
        "exp": now + delta,
    }
    return jwt.encode(payload, secret, algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> int:
    """Decode and validate an HS256 access token and return its integer user ID."""
    secret = _get_validated_jwt_secret()
    if not token:
        raise InvalidTokenError("Invalid or expired token.")

    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[JWT_ALGORITHM],
            options={"require": ["sub", "exp", "iat", "type"]},
        )
    except jwt.PyJWTError as exc:
        raise InvalidTokenError("Invalid or expired token.") from exc

    if payload.get("type") != "access":
        raise InvalidTokenError("Invalid or expired token.")

    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub.isdigit():
        raise InvalidTokenError("Invalid or expired token.")

    user_id = int(sub)
    if user_id <= 0:
        raise InvalidTokenError("Invalid or expired token.")
    return user_id
