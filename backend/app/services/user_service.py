from functools import lru_cache

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import hash_password, verify_password
from app.models.user import User
from app.schemas.auth import UserLoginRequest
from app.schemas.user import UserRegisterRequest, normalize_email


@lru_cache(maxsize=1)
def _get_dummy_password_hash() -> str:
    """Return a cached Argon2 hash used for constant-time missing-user checks."""
    return hash_password("valoxis-timing-mitigation-dummy-secret")


class DuplicateEmailError(Exception):
    """Raised when attempting to register with an already-used email address."""

    def __init__(self, email: str) -> None:
        self.email = email
        super().__init__("An account with this email already exists.")


class InvalidCredentialsError(Exception):
    """Raised when login credentials do not match an existing user."""

    def __init__(self) -> None:
        super().__init__("Invalid email or password.")


class InactiveUserError(Exception):
    """Raised when a valid account is disabled/inactive."""

    def __init__(self) -> None:
        super().__init__("Inactive user account.")


def _email_exists(db: Session, email: str) -> bool:
    return db.scalar(select(User.id).where(User.email == email)) is not None


def get_user_by_id(db: Session, user_id: int) -> User | None:
    """Fetch a user by primary key ID."""
    return db.get(User, user_id)


def authenticate_user(db: Session, payload: UserLoginRequest) -> User:
    """Verify user credentials and ensure the account is active."""
    email = normalize_email(str(payload.email))
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        # Perform dummy Argon2 verification to reduce email-enumeration timing delta.
        verify_password(payload.password, _get_dummy_password_hash())
        raise InvalidCredentialsError()
    if not verify_password(payload.password, user.hashed_password):
        raise InvalidCredentialsError()
    if not user.is_active:
        raise InactiveUserError()
    return user


def register_user(db: Session, payload: UserRegisterRequest) -> User:
    """Register a new user with normalized email and Argon2-hashed password."""
    email = normalize_email(str(payload.email))
    if _email_exists(db, email):
        raise DuplicateEmailError(email)

    user = User(
        email=email,
        hashed_password=hash_password(payload.password),
        full_name=payload.full_name,
    )
    db.add(user)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if _email_exists(db, email):
            raise DuplicateEmailError(email)
        raise

    db.refresh(user)
    return user
