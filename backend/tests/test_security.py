import pytest

from app.core.security import hash_password, verify_password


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
