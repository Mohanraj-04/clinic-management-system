from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app.core.config import settings
from app.core.security import (
    JWT_ALGORITHM,
    InvalidTokenError,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)

TEST_JWT_SECRET = "synthetic-test-jwt-secret-key-at-least-32-bytes"


def test_hash_password_differs_from_plaintext_and_uses_argon2() -> None:
    plaintext = "ClinicSecure#2026"
    hashed = hash_password(plaintext)

    assert isinstance(hashed, str)
    assert hashed != plaintext
    assert hashed.startswith("$argon2id$")


def test_hash_password_uses_unique_salts() -> None:
    plaintext = "SamePassword#2026"
    first_hash = hash_password(plaintext)
    second_hash = hash_password(plaintext)

    assert first_hash != second_hash
    assert verify_password(plaintext, first_hash) is True
    assert verify_password(plaintext, second_hash) is True


def test_verify_password_succeeds_for_correct_and_fails_for_wrong_password() -> None:
    plaintext = "CorrectHorseBatteryStaple!"
    hashed = hash_password(plaintext)

    assert verify_password(plaintext, hashed) is True
    assert verify_password("WrongPassword!", hashed) is False


def test_password_is_not_stripped_or_lowercased() -> None:
    exact_password = "  MyMixedCaseSecret!  "
    hashed = hash_password(exact_password)

    assert verify_password(exact_password, hashed) is True
    assert verify_password(exact_password.strip(), hashed) is False
    assert verify_password(exact_password.lower(), hashed) is False


def test_hash_password_rejects_empty_string() -> None:
    with pytest.raises(ValueError, match="Password must not be empty"):
        hash_password("")


@pytest.mark.parametrize(
    ("plain", "hashed"),
    [
        ("", "$argon2id$v=19$m=65536,t=3,p=4$invalidsalt$invalidhash"),
        ("SomePassword123", ""),
        ("SomePassword123", "not-a-valid-hash"),
        ("SomePassword123", "$argon2id$v=19$m=65536,t=3,p=4$malformed"),
    ],
)
def test_verify_password_handles_empty_and_malformed_inputs_safely(
    plain: str,
    hashed: str,
) -> None:
    assert verify_password(plain, hashed) is False


def test_create_and_decode_access_token_round_trip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "jwt_secret_key", TEST_JWT_SECRET)
    monkeypatch.setattr(settings, "jwt_access_token_expire_minutes", 30)

    token = create_access_token(subject=42)
    decoded_user_id = decode_access_token(token)
    assert decoded_user_id == 42

    raw_claims = jwt.decode(token, TEST_JWT_SECRET, algorithms=[JWT_ALGORITHM])
    assert raw_claims["sub"] == "42"
    assert raw_claims["type"] == "access"
    assert raw_claims["exp"] - raw_claims["iat"] == 1800


@pytest.mark.parametrize("bad_secret", ["", "short-secret-under-32-bytes"])
def test_jwt_helpers_reject_missing_or_short_secret(
    monkeypatch: pytest.MonkeyPatch,
    bad_secret: str,
) -> None:
    monkeypatch.setattr(settings, "jwt_secret_key", bad_secret)

    with pytest.raises(RuntimeError, match="at least 32 bytes"):
        create_access_token(subject=1)

    with pytest.raises(RuntimeError, match="at least 32 bytes"):
        decode_access_token("any.token.value")


def test_create_access_token_rejects_non_positive_expiry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "jwt_secret_key", TEST_JWT_SECRET)

    with pytest.raises(ValueError, match="positive"):
        create_access_token(subject=1, expires_delta=timedelta(seconds=0))


def test_decode_access_token_rejects_expired_tampered_and_invalid_claims(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "jwt_secret_key", TEST_JWT_SECRET)

    now = datetime.now(timezone.utc)
    expired_token = jwt.encode(
        {
            "sub": "1",
            "type": "access",
            "iat": now - timedelta(minutes=10),
            "exp": now - timedelta(minutes=1),
        },
        TEST_JWT_SECRET,
        algorithm=JWT_ALGORITHM,
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(expired_token)

    wrong_secret_token = jwt.encode(
        {
            "sub": "1",
            "type": "access",
            "iat": now,
            "exp": now + timedelta(minutes=10),
        },
        "another-synthetic-test-jwt-secret-32bytes",
        algorithm=JWT_ALGORITHM,
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(wrong_secret_token)

    wrong_type_token = jwt.encode(
        {
            "sub": "1",
            "type": "refresh",
            "iat": now,
            "exp": now + timedelta(minutes=10),
        },
        TEST_JWT_SECRET,
        algorithm=JWT_ALGORITHM,
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(wrong_type_token)

    non_numeric_sub = jwt.encode(
        {
            "sub": "not-an-int",
            "type": "access",
            "iat": now,
            "exp": now + timedelta(minutes=10),
        },
        TEST_JWT_SECRET,
        algorithm=JWT_ALGORITHM,
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(non_numeric_sub)

    zero_sub = jwt.encode(
        {
            "sub": "0",
            "type": "access",
            "iat": now,
            "exp": now + timedelta(minutes=10),
        },
        TEST_JWT_SECRET,
        algorithm=JWT_ALGORITHM,
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(zero_sub)

    unsigned_token = jwt.encode(
        {
            "sub": "1",
            "type": "access",
            "iat": now,
            "exp": now + timedelta(minutes=10),
        },
        "",
        algorithm="none",
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(unsigned_token)

    with pytest.raises(InvalidTokenError):
        decode_access_token("")


@pytest.mark.parametrize("missing_claim", ["sub", "exp", "iat", "type"])
def test_decode_access_token_rejects_missing_required_claim(
    monkeypatch: pytest.MonkeyPatch,
    missing_claim: str,
) -> None:
    monkeypatch.setattr(settings, "jwt_secret_key", TEST_JWT_SECRET)

    now = datetime.now(timezone.utc)
    claims = {
        "sub": "1",
        "type": "access",
        "iat": now,
        "exp": now + timedelta(minutes=10),
    }
    claims.pop(missing_claim)

    token = jwt.encode(claims, TEST_JWT_SECRET, algorithm=JWT_ALGORITHM)
    with pytest.raises(InvalidTokenError):
        decode_access_token(token)


def test_decode_access_token_rejects_disallowed_hs512_algorithm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "jwt_secret_key", TEST_JWT_SECRET)

    now = datetime.now(timezone.utc)
    hs512_secret = "synthetic-hs512-test-secret-key-at-least-64-bytes-long-for-sha512"
    hs512_token = jwt.encode(
        {
            "sub": "1",
            "type": "access",
            "iat": now,
            "exp": now + timedelta(minutes=10),
        },
        hs512_secret,
        algorithm="HS512",
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(hs512_token)
